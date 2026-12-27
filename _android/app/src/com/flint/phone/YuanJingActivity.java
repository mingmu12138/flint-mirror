package com.flint.phone;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.SslErrorHandler;
import android.net.ConnectivityManager;
import android.net.NetworkInfo;
import android.net.http.SslError;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URI;
import java.util.HashMap;
import java.util.Map;

/**
 * 燧镜手机版里的第二个功能：远镜（手机看电脑）。
 *
 * 同一个 APK、同一个包名，这里是一个 WebView 壳。v1.20.0 起存两组地址：
 * 在家那条（局域网）和出门那条（外网 / 隧道），启动时先探局域网，
 * 1.2 秒不通就自动切外网 —— 用户不用再记得手动改。
 *
 * 探测只做 TCP 握手，不发 HTTP 请求：远镜是「有连接才开始采集」，
 * 发个请求过去等于让电脑开始推流。
 */
public class YuanJingActivity extends Activity {

    private static final String PREF = "yuanjing";

    // 旧版只有一组，升级时按地址形态归到 lan 或 wan
    private static final String OLD_URL = "url";
    private static final String OLD_HOST = "host";
    private static final String OLD_PORT = "port";

    private static final String LAN = "lan";
    private static final String WAN = "wan";

    private static final int DEFAULT_PORT = 8088;
    private static final int PROBE_LAN_MS = 1200;
    // 外网走的是打洞失败后的中继：单程实测 350ms～1.2s，TCP 握手加首包要几个来回。
    // 原来给 2500ms，跟 8848 那条的 6000ms 比短了一半多，外网必挂 —— 表现就是打开远镜黑屏。
    private static final int PROBE_WAN_MS = 6000;
    // 中继会抖，一次不过不等于不通；再给一次，短一些（同一条链路上只要服务在，3 秒足够）
    private static final int PROBE_WAN_RETRY_MS = 3000;

    // 电脑端只认带这个头的请求；和 core/config.py 的 APP_KEY 必须一致
    private static final String APP_KEY = "yj-app-d41f7c82a6";
    private static final String APP_HDR = "X-YJ-App";

    private WebView web;
    private FrameLayout root;
    private SharedPreferences sp;
    private TextView gear;
    private TextView errView;

    // 上次探测结果，设置页直接显示，省得用户再猜一次
    private volatile boolean okLan = false;
    private volatile boolean okWan = false;
    private volatile boolean probed = false;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        sp = getSharedPreferences(PREF, MODE_PRIVATE);
        migrateLegacy();
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        String direct = getIntent() == null ? null : getIntent().getStringExtra("url");
        if (direct != null && direct.trim().length() > 0) {
            saveDirect(direct.trim());
        }

        root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);

        web = new WebView(this);
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
        web.setLayoutParams(lp);
        web.setBackgroundColor(Color.BLACK);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);
        s.setLoadWithOverviewMode(false);
        s.setUseWideViewPort(true);
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        if (Build.VERSION.SDK_INT >= 26) s.setSafeBrowsingEnabled(false);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError err) {
                handler.proceed();
            }

            @Override
            public void onReceivedError(WebView view, int errorCode,
                                        String description, String failingUrl) {
                if (failingUrl != null && failingUrl.startsWith("http")) {
                    showErr("页面加载失败（" + errorCode + "）\n"
                            + description + "\n" + failingUrl);
                }
            }
        });
        web.setWebChromeClient(new WebChromeClient());
        root.addView(web);

        gear = new TextView(this);
        gear.setText("⚙");
        gear.setTextSize(20);
        gear.setTextColor(Color.parseColor("#88FFFFFF"));
        gear.setGravity(Gravity.CENTER);
        int pad = dp(10);
        gear.setPadding(pad, pad, pad, pad);
        FrameLayout.LayoutParams glp = new FrameLayout.LayoutParams(dp(44), dp(44));
        glp.gravity = Gravity.TOP | Gravity.END;
        glp.topMargin = dp(6);
        glp.rightMargin = dp(6);
        gear.setLayoutParams(glp);
        gear.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { showSetup(true); }
        });
        root.addView(gear);

        // 出错了得让人看见，不能只剩一块黑
        errView = new TextView(this);
        errView.setTextColor(Color.parseColor("#FFFF8080"));
        errView.setTextSize(13);
        errView.setPadding(dp(16), dp(64), dp(16), dp(16));
        errView.setVisibility(View.GONE);
        root.addView(errView);

        setContentView(root);
        hideBars();
        boot();
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    // ---------------- 地址存取 ----------------

    private String urlOf(String slot) {
        String full = sp.getString("url_" + slot, "");
        if (full.length() > 0) return full;
        String h = sp.getString("host_" + slot, "");
        if (h.length() == 0) return null;
        int port = sp.getInt("port_" + slot, DEFAULT_PORT);
        if (h.contains(":") && !h.startsWith("[")) h = "[" + h + "]";
        return "https://" + h + ":" + port + "/";
    }

    private String endpoint(String slot) {
        String full = sp.getString("url_" + slot, "");
        String h = sp.getString("host_" + slot, "");
        int port = sp.getInt("port_" + slot, DEFAULT_PORT);
        if (h.length() == 0 && full.length() > 0) {
            String[] hp = splitUrl(full);
            if (hp == null) return "";
            return hp[0] + ":" + hp[1];
        }
        if (h.length() == 0) return "";
        return h + ":" + port;
    }

    private void saveSlot(String slot, String text) {
        SharedPreferences.Editor e = sp.edit();
        String[] hp = parseEndpoint(text);
        if (hp == null) {
            e.remove("url_" + slot).remove("host_" + slot).remove("port_" + slot).apply();
            return;
        }
        e.remove("url_" + slot)
                .putString("host_" + slot, hp[0])
                .putInt("port_" + slot, parseInt(hp[1], DEFAULT_PORT))
                .apply();
    }

    /** 扫码进来的整条链接：按地址形态猜它属于哪一条。
     *  192.168 / 172.16-31 / 169.254 是家里的网；10.x、100.64-127 是隧道。 */
    private void saveDirect(String url) {
        String[] hp = splitUrl(url);
        if (hp == null) return;
        String slot = looksLocal(hp[0]) ? LAN : WAN;
        sp.edit()
                .putString("url_" + slot, url)
                .putString("host_" + slot, hp[0])
                .putInt("port_" + slot, parseInt(hp[1], DEFAULT_PORT))
                // 主页面那层的「看电脑屏幕（远镜）」读的是无后缀那份，一起写，省得再填一遍
                .putString("url", url)
                .putString("host", "")
                .apply();
    }

    private void migrateLegacy() {
        boolean done = sp.getString("host_" + LAN, "").length() > 0
                || sp.getString("url_" + LAN, "").length() > 0
                || sp.getString("host_" + WAN, "").length() > 0
                || sp.getString("url_" + WAN, "").length() > 0;
        if (done) return;

        String u = sp.getString(OLD_URL, "");
        String h = sp.getString(OLD_HOST, "");
        if (u.length() == 0 && h.length() == 0) return;

        SharedPreferences.Editor e = sp.edit();
        if (u.length() > 0) {
            String[] hp = splitUrl(u);
            String slot = (hp != null && !looksLocal(hp[0])) ? WAN : LAN;
            e.putString("url_" + slot, u);
            if (hp != null) {
                e.putString("host_" + slot, hp[0]);
                e.putInt("port_" + slot, parseInt(hp[1], DEFAULT_PORT));
            }
        } else {
            String slot = looksLocal(h) ? LAN : WAN;
            e.putString("host_" + slot, h);
            e.putInt("port_" + slot, sp.getInt(OLD_PORT, DEFAULT_PORT));
        }
        e.remove(OLD_URL).remove(OLD_HOST).remove(OLD_PORT).apply();
    }

    private static boolean looksLocal(String host) {
        if (host == null) return true;
        if (host.startsWith("192.168.")) return true;
        if (host.startsWith("169.254.")) return true;
        if (host.startsWith("172.")) {
            int dot = host.indexOf('.', 4);
            if (dot > 0) {
                try {
                    int b = Integer.parseInt(host.substring(4, dot));
                    if (b >= 16 && b <= 31) return true;
                } catch (NumberFormatException ignored) {}
            }
        }
        return false;
    }

    private static int parseInt(String v, int fallback) {
        try {
            return Integer.parseInt(v);
        } catch (Exception e) {
            return fallback;
        }
    }

    private static String[] splitUrl(String url) {
        try {
            URI u = URI.create(url.trim());
            String h = u.getHost();
            if (h == null || h.length() == 0) return null;
            int p = u.getPort();
            if (p <= 0) p = "https".equalsIgnoreCase(u.getScheme()) ? 443 : DEFAULT_PORT;
            return new String[]{h, String.valueOf(p)};
        } catch (Exception e) {
            return null;
        }
    }

    private static String[] parseEndpoint(String text) {
        String s = (text == null ? "" : text).trim()
                .replace("：", ":")
                .replace("https://", "").replace("http://", "")
                .replace("/", "");
        if (s.length() == 0) return null;
        int i = s.lastIndexOf(':');
        if (i <= 0) return new String[]{s, String.valueOf(DEFAULT_PORT)};
        String h = s.substring(0, i).trim();
        String p = s.substring(i + 1).trim();
        if (h.length() == 0) return null;
        return new String[]{h, String.valueOf(parseInt(p, DEFAULT_PORT))};
    }

    // ---------------- 启动与探测 ----------------

    private void boot() {
        final String uLan = urlOf(LAN);
        final String uWan = urlOf(WAN);

        if (uLan == null && uWan == null) {
            showSetup(false);
            return;
        }
        if (uLan != null && uWan != null && uLan.equals(uWan)) {
            loadUrl(uLan);
            return;
        }

        probed = false;
        new Thread(new Runnable() {
            public void run() {
                // 不在 WiFi 上就直接探外网：原来不管在哪都先花 1.2 秒撞一次局域网地址，
                // 撞不到再走外网，白白多等一秒多。
                final boolean wifi = isOnWifi();
                boolean a = false;
                boolean b = false;
                if (wifi && uLan != null) {
                    a = probe(uLan, PROBE_LAN_MS);
                    if (!a) a = probe(uLan, PROBE_LAN_MS);       // 局域网丢一次包也会失手
                }
                if (!a && uWan != null) {
                    b = probe(uWan, PROBE_WAN_MS);
                    if (!b) b = probe(uWan, PROBE_WAN_RETRY_MS);
                }
                okLan = a;
                okWan = b;
                probed = true;
                final String pick = a ? uLan : (b ? uWan : null);
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (pick != null) {
                            loadUrl(pick);
                        } else {
                            showSetup(true);
                        }
                    }
                });
            }
        }, "yj-probe").start();
    }

    /** 当前是不是连在 WiFi 上。判定不了就按"在 WiFi"处理，宁可多等也不漏掉局域网。 */
    private boolean isOnWifi() {
        try {
            ConnectivityManager cm = (ConnectivityManager)
                    getSystemService(CONNECTIVITY_SERVICE);
            if (cm == null) return true;
            NetworkInfo ni = cm.getActiveNetworkInfo();
            if (ni == null || !ni.isConnected()) return false;
            return ni.getType() == ConnectivityManager.TYPE_WIFI;
        } catch (Exception e) {
            return true;
        }
    }

    /** 只连端口，连上就断。握手成功即视为通。 */
    private static boolean probe(String url, int timeoutMs) {
        String[] hp = splitUrl(url);
        if (hp == null) return false;
        Socket s = new Socket();
        try {
            s.connect(new InetSocketAddress(hp[0], parseInt(hp[1], DEFAULT_PORT)), timeoutMs);
            return true;
        } catch (Exception e) {
            return false;
        } finally {
            try { s.close(); } catch (Exception ignored) {}
        }
    }

    private void showErr(String msg) {
        if (errView == null) return;
        errView.setText(msg);
        errView.setVisibility(View.VISIBLE);
    }

    private void loadUrl(String url) {
        if (url == null) {
            showSetup(true);
            return;
        }
        if (errView != null) errView.setVisibility(View.GONE);
        // 自签证书点继续后 WebView 会重发请求，附加头会丢；URL 上也带一张通行证兜底
        if (url.indexOf("k=") < 0) {
            url = url + (url.indexOf("?") >= 0 ? "&" : "?") + "k=" + APP_KEY;
        }
        Map<String, String> hdr = new HashMap<String, String>();
        hdr.put(APP_HDR, APP_KEY);
        web.loadUrl(url, hdr);
    }

    // ---------------- 设置页 ----------------

    private String statusText() {
        if (!probed) return "点「连接」会先试局域网；不在 WiFi 上就直接走外网，外网给 6 秒。";
        String a = okLan ? "通" : "连不上";
        String b = okWan ? "通" : "连不上";
        if (okLan || okWan) return "上次探测 · 局域网 " + a + " · 外网 " + b;
        return "上次探测 · 局域网 " + a + " · 外网 " + b
                + "\n两条都不通：电脑上的远镜启用了没？手机和电脑在同一 WiFi 吗？";
    }

    private void showSetup(boolean cancelable) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int p = dp(18);
        box.setPadding(p, p, p, p);

        TextView tip = new TextView(this);
        tip.setText("电脑上打开燧镜 → 模组页 → 远镜 → 启用，再用这里扫那张码。\n"
                + "扫码会自动填到对应那一行；手填就填「地址:端口」。\n"
                + "两条都填上，出门时会自动用外网那条。");
        tip.setTextSize(13);
        box.addView(tip);

        TextView st = new TextView(this);
        st.setText(statusText());
        st.setTextSize(12);
        st.setPadding(0, dp(8), 0, dp(8));
        box.addView(st);

        TextView lanTip = new TextView(this);
        lanTip.setText("在家 · 局域网");
        lanTip.setTextSize(12);
        box.addView(lanTip);
        final EditText lanIn = new EditText(this);
        lanIn.setHint("192.168.5.11:8088");
        lanIn.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        lanIn.setText(endpoint(LAN));
        box.addView(lanIn);

        TextView wanTip = new TextView(this);
        wanTip.setText("在外 · 外网（可留空）");
        wanTip.setTextSize(12);
        wanTip.setPadding(0, dp(8), 0, 0);
        box.addView(wanTip);
        final EditText wanIn = new EditText(this);
        wanIn.setHint("10.62.66.190:8088");
        wanIn.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        wanIn.setText(endpoint(WAN));
        box.addView(wanIn);

        AlertDialog.Builder b = new AlertDialog.Builder(this)
                .setTitle("连接哪台电脑（远镜）")
                .setView(box)
                .setPositiveButton("连接", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        saveSlot(LAN, lanIn.getText().toString());
                        saveSlot(WAN, wanIn.getText().toString());
                        if (urlOf(LAN) == null && urlOf(WAN) == null) {
                            if (!cancelable) finish();
                            return;
                        }
                        boot();
                    }
                })
                .setNegativeButton(cancelable ? "取消" : "退出", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        if (!cancelable) finish();
                    }
                });
        if (cancelable) {
            b.setNeutralButton("重新探测", new DialogInterface.OnClickListener() {
                public void onClick(DialogInterface d, int w) { boot(); }
            });
        }
        b.show();
    }

    private void hideBars() {
        View v = getWindow().getDecorView();
        v.setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
    }

    @Override
    public void onWindowFocusChanged(boolean has) {
        super.onWindowFocusChanged(has);
        if (has) hideBars();
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            new AlertDialog.Builder(this)
                    .setTitle("退出远镜？")
                    .setPositiveButton("退出", new DialogInterface.OnClickListener() {
                        public void onClick(DialogInterface d, int w) { finish(); }
                    })
                    .setNegativeButton("再待会", null)
                    .show();
        }
    }

    @Override
    protected void onPause() {
        if (web != null) web.onPause();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.onResume();
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            root.removeView(web);
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
