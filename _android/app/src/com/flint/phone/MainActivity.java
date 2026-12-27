package com.flint.phone;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.ClipData;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ActivityInfo;
import android.content.res.Configuration;
import android.database.Cursor;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkInfo;
import android.net.NetworkRequest;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.os.VibratorManager;
import android.provider.OpenableColumns;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.SslErrorHandler;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.ValueCallback;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends Activity {

    private static final int REQ_QR = 21;
    private static final int REQ_FILE = 22;

    private static final String INK = "#0A0E14";
    private static final String NEON = "#2CF0C0";
    private static final String FG = "#EAF6F2";
    private static final String DIM = "#9FB4B0";

    private SharedPreferences sp;
    private WebView web;
    private LinearLayout box;
    private TextView status;
    private ValueCallback<Uri[]> fileCb;

    /** 页面外壳：连接页 / 燧镜网页 / 远镜画面都塞在这一层里，靠切换子 View 走，不换 Activity。 */
    private FrameLayout shell;
    /** 远镜画面：盖在燧镜页面上面的一层，收起来就回到原页面，不用按返回跳来跳去。 */
    private FrameLayout yjWrap;
    private WebView yj;
    private String yjLoaded;      // yj 里现在挂着的地址，不换地址就不再重载页面
    private boolean yjFull;       // 遥控画面开着时收着状态栏

    private static final String YJ_APP_KEY = "yj-app-d41f7c82a6";
    private static final String YJ_HDR = "X-YJ-App";
    private static final int YJ_PORT = 8088;

    /** 远镜的陀螺仪瞄准：这边只管读姿态、积角度，像素换算交给网页。 */
    private SensorManager yjSm;
    private Sensor yjRotSensor;
    private boolean yjGyroOn = false;
    private boolean yjGyroHasLast = false;
    private final float[] yjGyroLast = new float[3];
    private final Object yjGyroLock = new Object();
    private double yjGyroAccX = 0, yjGyroAccY = 0;      // 弧度，等网页来取

    private String foundIp;
    private int foundPort = 8848;

    // 同一个电脑两个地址：在家走局域网（快），在外面走 Tailscale / 公网。token 是同一个。
    private String curBase;       // 网页现在用的是哪条地址
    private String curToken;
    private String fallbackFrom;  // 已经从哪条退过一次，防止两条地址来回跳
    private boolean switching;    // 正在自动换地址，别再叠一层
    private ConnectivityManager.NetworkCallback netCb;   // 系统网络变化回调
    private boolean retrying;     // 掉线后已经在自动重连，别再叠一层
    private long lastAuto;        // 最近一次自动连接的时间，挡住网络回调的重复触发

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        sp = getSharedPreferences("flint", MODE_PRIVATE);
        getWindow().setStatusBarColor(Color.parseColor(INK));
        getWindow().setNavigationBarColor(Color.parseColor(INK));

        shell = new FrameLayout(this);
        shell.setBackgroundColor(Color.parseColor(INK));
        setContentView(shell);
        buildYuanJing();

        String base = sp.getString("base", "");
        String tk = sp.getString("token", "");
        if (!base.isEmpty() && !tk.isEmpty()) {
            autoConnect(base, tk);
        } else {
            showConnect();
        }
        startNetWatch();
        handleDeepLink(getIntent());
    }

    @Override
    protected void onNewIntent(Intent it) {
        super.onNewIntent(it);
        setIntent(it);
        handleDeepLink(it);
    }

    /** flint://yj?u=<整条链接>：从聊天里点一下直接进远镜，不用再扫码。 */
    private void handleDeepLink(Intent it) {
        if (it == null || it.getData() == null) return;
        Uri d = it.getData();
        if (!"flint".equals(d.getScheme())) return;
        String u = d.getQueryParameter("u");
        if (u == null) u = d.getQueryParameter("url");
        if (u == null) return;
        u = u.trim();
        if (!u.startsWith("https://") && !u.startsWith("http://")) return;
        startYuanJing(u);
    }

    @Override
    protected void onResume() {
        super.onResume();
        // 每次回到前台看一眼：连上 WiFi 就换回局域网地址，出门就换到外网地址
        if (!switching) maybeSwitchAddr();
    }

    /**
     * 盯着系统网络变化。只靠 onResume 不够：人就停在页面上，WiFi 断了自动切流量，
     * 这一步不会触发 onResume，页面继续往局域网地址上撞，撞失败就退回连接页、
     * 又要手填地址和配对码。注册回调后，网络一变就自己重新选路。
     */
    private void startNetWatch() {
        if (netCb != null) return;
        try {
            ConnectivityManager cm = (ConnectivityManager)
                    getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) return;
            netCb = new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(Network n) {
                    scheduleSwitch();
                }

                @Override
                public void onLost(Network n) {
                    scheduleSwitch();
                }
            };
            NetworkRequest req = new NetworkRequest.Builder()
                    .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                    .build();
            cm.registerNetworkCallback(req, netCb);
        } catch (Throwable ignored) {
            netCb = null;
        }
    }

    private void stopNetWatch() {
        if (netCb == null) return;
        try {
            ConnectivityManager cm = (ConnectivityManager)
                    getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm != null) cm.unregisterNetworkCallback(netCb);
        } catch (Throwable ignored) {
        }
        netCb = null;
    }

    /**
     * 网络刚变的那一下地址还没就绪，等 800ms 再判。
     * onAvailable / onLost 可能连着来两次，靠 switching / retrying / lastAuto 挡住重复动作。
     */
    private void scheduleSwitch() {
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            public void run() {
                if (switching || retrying) return;
                if (web != null) {
                    maybeSwitchAddr();
                    return;
                }
                // 还停在连接页：网络回来了就自己再连一次，别等人手点
                String tk = sp.getString("token", "");
                if (tk == null || tk.isEmpty()) return;
                if (System.currentTimeMillis() - lastAuto < 6000) return;
                lastAuto = System.currentTimeMillis();
                retrying = true;
                autoConnect(sp.getString("base_lan", ""), tk);
                new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
                    public void run() {
                        retrying = false;
                    }
                }, 8000);
            }
        }, 800);
    }

    // ------------------------------------------------------------------ 工具
    private int dp(float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v,
                getResources().getDisplayMetrics());
    }

    private Button mkBtn(String text, boolean primary) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(14);
        b.setPadding(dp(14), dp(11), dp(14), dp(11));
        GradientDrawable g = new GradientDrawable();
        g.setCornerRadius(dp(12));
        if (primary) {
            g.setColor(Color.parseColor(NEON));
            b.setTextColor(Color.parseColor("#04211A"));
        } else {
            g.setColor(Color.parseColor("#12222A"));
            g.setStroke(dp(1), Color.parseColor("#2E7C6C"));
            b.setTextColor(Color.parseColor(FG));
        }
        b.setBackground(g);
        return b;
    }

    private EditText mkInput(String hint, boolean number, int max) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setHintTextColor(Color.parseColor("#6E8480"));
        e.setTextColor(Color.parseColor(FG));
        e.setTextSize(14);
        e.setSingleLine(true);
        e.setPadding(dp(12), dp(10), dp(12), dp(10));
        if (number) e.setInputType(InputType.TYPE_CLASS_NUMBER);
        if (max > 0) {
            e.setFilters(new android.text.InputFilter[]{
                    new android.text.InputFilter.LengthFilter(max)});
        }
        GradientDrawable g = new GradientDrawable();
        g.setCornerRadius(dp(11));
        g.setColor(Color.parseColor("#111C22"));
        g.setStroke(dp(1), Color.parseColor("#24343C"));
        e.setBackground(g);
        return e;
    }

    private TextView mkText(String text, float size, String color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(size);
        t.setTextColor(Color.parseColor(color));
        if (bold) t.setTypeface(null, android.graphics.Typeface.BOLD);
        return t;
    }

    private void say(String text) {
        if (status != null) status.setText(text);
    }

    private void uiSay(final String text) {
        runOnUiThread(new Runnable() {
            public void run() {
                say(text);
            }
        });
    }

    private void toast(String t) {
        Toast.makeText(this, t, Toast.LENGTH_SHORT).show();
    }

    // ------------------------------------------------------------ 页面切换
    /** 换掉底下的页面；远镜那层永远保持在最上面，收起时是 GONE 不挡事。 */
    private void setPage(View v) {
        if (shell == null) return;
        shell.removeAllViews();
        shell.addView(v, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        if (yjWrap != null) {
            shell.addView(yjWrap, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        }
    }

    // ------------------------------------------------------------ 远镜
    private SharedPreferences yjPref() {
        return getSharedPreferences("yuanjing", MODE_PRIVATE);
    }

    /** 上次连的那台：整条带 token 的链接优先，没有就拿 IP + 端口拼。 */
    /** 主页面存一份，「远镜」独立页各存 lan/wan 两份，谁存过都算数。 */
    private String yjUrl() {
        SharedPreferences p = yjPref();
        boolean wifi = onWifi();
        // 先挑跟当前网络同一侧的那条：在家走局域网（几毫秒），在外才走隧道（几百毫秒）。
        // 顺序反过来会很难受 —— 在家也拿隧道地址连，隧道不一定直连，
        // 一旦绕到国外中继，画面就成了几百毫秒的幻灯片。
        String u = slotUrl(wifi ? "lan" : "wan");
        if (!u.isEmpty()) return u;
        u = slotUrl(wifi ? "wan" : "lan");
        if (!u.isEmpty()) return u;

        // 两个槽都还没有（第一次用）：退回上次存过的那条
        String full = p.getString("url", "");
        if (!full.isEmpty() && usableNow(hostOfUrl(full), wifi)) return full;
        String host = p.getString("host", "");
        if (!host.isEmpty() && usableNow(host, wifi)) {
            int port = p.getInt("port", YJ_PORT);
            if (host.contains(":") && !host.startsWith("[")) host = "[" + host + "]";
            return "https://" + host + ":" + port + "/";
        }
        return "";
    }

    /** 读一个槽里的整条地址，没有就返回空串。 */
    private String slotUrl(String slot) {
        SharedPreferences p = yjPref();
        String full = p.getString("url_" + slot, "");
        if (!full.isEmpty()) return full;
        String host = p.getString("host_" + slot, "");
        if (host.isEmpty()) return "";
        int port = p.getInt("port_" + slot, YJ_PORT);
        if (host.contains(":") && !host.startsWith("[")) host = "[" + host + "]";
        return "https://" + host + ":" + port + "/";
    }

    /** 这条地址现在能不能用：局域网地址只在家里的 WiFi 下有意义，外网地址任何时候都能用。 */
    private static boolean usableNow(String host, boolean wifi) {
        if (host == null || host.length() == 0) return false;
        return !looksLocal(host) || wifi;
    }

    /** 从 https://1.2.3.4:8080/x 里把 1.2.3.4 抠出来。 */
    private static String hostOfUrl(String url) {
        if (url == null) return "";
        String h = url.replaceFirst("^[a-zA-Z]+://", "");
        int slash = h.indexOf('/');
        if (slash >= 0) h = h.substring(0, slash);
        if (h.startsWith("[")) {
            int rb = h.indexOf(']');
            return rb > 0 ? h.substring(1, rb) : h;
        }
        int colon = h.indexOf(':');
        if (colon > 0) h = h.substring(0, colon);
        return h;
    }

    /** 跟当前这条相反的那个槽：当前是局域网就取外网，反之取局域网。 */
    private String otherYjUrl(String cur) {
        String slot = looksLocal(hostOfUrl(cur)) ? "wan" : "lan";
        SharedPreferences p = yjPref();
        String full = p.getString("url_" + slot, "");
        if (!full.isEmpty()) return full;
        String host = p.getString("host_" + slot, "");
        if (host.isEmpty()) return "";
        int port = p.getInt("port_" + slot, YJ_PORT);
        if (host.contains(":") && !host.startsWith("[")) host = "[" + host + "]";
        return "https://" + host + ":" + port + "/";
    }

    /** 先摸一下这扇门开没开：只做 TCP 连接，1.2 秒足够判断。 */
    private static boolean probeYj(String url) {
        String h = hostOfUrl(url);
        if (h.isEmpty()) return false;
        int port = YJ_PORT;
        String noScheme = url.replaceFirst("^[a-zA-Z]+://", "");
        int slash = noScheme.indexOf('/');
        if (slash >= 0) noScheme = noScheme.substring(0, slash);
        if (!noScheme.startsWith("[")) {
            int c = noScheme.lastIndexOf(':');
            if (c > 0) {
                try {
                    port = Integer.parseInt(noScheme.substring(c + 1));
                } catch (NumberFormatException ignored) {
                }
            }
        }
        java.net.Socket s = new java.net.Socket();
        try {
            s.connect(new java.net.InetSocketAddress(h, port), 1200);
            return true;
        } catch (Exception e) {
            return false;
        } finally {
            try {
                s.close();
            } catch (Exception ignored) {
            }
        }
    }

    /** 建远镜那层：黑底 WebView + 左上角一个「✕ 遥控」小按钮，画面本身占满整屏。 */
    private void buildYuanJing() {
        if (yjWrap != null) return;
        yjWrap = new FrameLayout(this);
        yjWrap.setBackgroundColor(Color.BLACK);

        yj = new WebView(this);
        WebSettings s = yj.getSettings();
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
        if (android.os.Build.VERSION.SDK_INT >= 26) s.setSafeBrowsingEnabled(false);
        yj.setBackgroundColor(Color.BLACK);
        yj.setOverScrollMode(View.OVER_SCROLL_NEVER);
        yj.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedSslError(WebView v, SslErrorHandler h,
                                           SslError e) {

                h.proceed();     // 自签证书，别拦
            }
        });
        yj.setWebChromeClient(new WebChromeClient());

        // 陀螺仪和震动只有原生能给，走一个小桥接：网页每帧取一次角度增量，按键时叫一记短震
        yjSm = (SensorManager) getSystemService(Context.SENSOR_SERVICE);
        if (yjSm != null) {
            // 游戏姿态向量没有磁力计漂移，比地磁那套稳；没有就逐个退
            yjRotSensor = yjSm.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR);
            if (yjRotSensor == null) yjRotSensor = yjSm.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR);
            if (yjRotSensor == null) yjRotSensor = yjSm.getDefaultSensor(Sensor.TYPE_GYROSCOPE);
        }
        yj.addJavascriptInterface(new Object() {
            @android.webkit.JavascriptInterface
            public void gyro(int on) {
                if (on != 0) yjGyroStart(); else yjGyroStop();
            }

            /** 取走这一帧攒下的转角，单位微弧度，「横向,纵向」；没有变化回空串 */
            @android.webkit.JavascriptInterface
            public String gyroDelta() {
                synchronized (yjGyroLock) {
                    long ix = Math.round(yjGyroAccX * 1e6);
                    long iy = Math.round(yjGyroAccY * 1e6);
                    yjGyroAccX = 0;
                    yjGyroAccY = 0;
                    if (ix == 0 && iy == 0) return "";
                    return ix + "," + iy;
                }
            }

            @android.webkit.JavascriptInterface
            public void vibrate(int ms) {
                yjVibrate(ms);
            }

            /** 带振幅的震动：网页给「时长 + 振幅」，关/弱/中/强就靠这个分档 */
            @android.webkit.JavascriptInterface
            public void vibrate2(int ms, int amp) {
                yjVibrate(ms, amp);
            }

            /** 设置里点「退出远镜」：退回燧镜主界面 */
            @android.webkit.JavascriptInterface
            public void closeRemote() {
                runOnUiThread(new Runnable() {
                    public void run() {
                        closeYuanJing();
                    }
                });
            }

            /** 设置里点「换电脑」：先收起当前这层，再弹原生地址框，填完直接重投 */
            @android.webkit.JavascriptInterface
            public void pickComputer() {
                runOnUiThread(new Runnable() {
                    public void run() {
                        closeYuanJing();
                        yjSetup(true);
                    }
                });
            }

            /** 设置里点「横竖屏对调」：跟系统自动旋转无关，直接翻过来 */
            @android.webkit.JavascriptInterface
            public void rotate() {
                runOnUiThread(new Runnable() {
                    public void run() {
                        int o = getResources().getConfiguration().orientation;
                        if (o == Configuration.ORIENTATION_LANDSCAPE) {
                            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
                        } else {
                            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE);
                        }
                    }
                });
            }
        }, "FlintYJ");

        // 原生浮钮全撤了：退出、装地址、转屏都进了网页右上角那颗齿轮，
        // 画面上不再压三个小方块。系统返回手势仍然能退出（onBackPressed）。
        yjWrap.addView(yj, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        yjWrap.setVisibility(View.GONE);
        shell.addView(yjWrap, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    /** 打开远镜：有链接就直接投，没连过就先问一次地址。 */
    private void startYuanJing(String url) {
        if (url != null && url.trim().length() > 0) {
            String u = url.trim();
            yjPref().edit().putString("url", u).putString("host", "").apply();
            saveYjSlot(u);          // 「远镜」独立页也认这份地址
        }
        if (yjUrl().isEmpty()) {
            yjSetup(false);
            return;
        }
        loadYuanJing();
    }

    /** 把整条链接按地址形态写进 lan/wan 槽，和「远镜」独立页共用一份。 */
    private void saveYjSlot(String url) {
        String h = url.replaceFirst("^[a-zA-Z]+://", "");
        int slash = h.indexOf('/');
        if (slash >= 0) h = h.substring(0, slash);
        int colon = h.lastIndexOf(':');
        int port = YJ_PORT;
        if (colon > 0 && h.indexOf(']') < 0) {
            try {
                port = Integer.parseInt(h.substring(colon + 1));
            } catch (Exception ignored) {
            }
            h = h.substring(0, colon);
        }
        if (h.isEmpty()) return;
        String slot = looksLocal(h) ? "lan" : "wan";
        yjPref().edit()
                .putString("url_" + slot, url)
                .putString("host_" + slot, h)
                .putInt("port_" + slot, port)
                .apply();
    }

    private static boolean looksLocal(String host) {
        if (host == null) return true;
        if (host.startsWith("192.168.") || host.startsWith("169.254.")
                || host.startsWith("127.") || host.equals("localhost")) return true;
        if (host.startsWith("10.")) return true;
        if (host.startsWith("172.")) {
            int dot = host.indexOf('.', 4);
            if (dot > 0) {
                try {
                    int b = Integer.parseInt(host.substring(4, dot));
                    if (b >= 16 && b <= 31) return true;
                } catch (NumberFormatException ignored) {
                }
            }
        }
        return false;
    }

    private void loadYuanJing() {
        boolean wasOpen = yjOpen();
        buildYuanJing();
        // 遥控画面是横的：这一层跟着手机怎么拿就怎么转，不等系统的自动旋转开关
        setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_FULL_SENSOR);
        java.util.Map<String, String> hdr = new java.util.HashMap<String, String>();
        hdr.put(YJ_HDR, YJ_APP_KEY);
        yjWrap.setVisibility(View.VISIBLE);
        yjWrap.bringToFront();
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        yjFullscreen(true);
        final String u0 = yjUrl();
        if (wasOpen && u0.equals(yjLoaded)) {
            // 已经开着同一个地址：只把它提到前面。重载页面会拆掉旧连接再建新连接，
            // 电脑那边一时分不清是走了还是又来了，就多出一条串流、第二次进来黑屏。
            return;
        }
        yjLoaded = u0;
        final java.util.Map<String, String> fhdr = new java.util.HashMap<String, String>(hdr);
        // 两个口子自动切换：这条不通就试另一条（家里那条 / 外面那条），
        // 别让人对着黑屏猜到底是哪边的问题。
        new Thread(new Runnable() {
            public void run() {
                String target = u0;
                if (!probeYj(u0)) {
                    String alt = otherYjUrl(u0);
                    if (!alt.isEmpty() && probeYj(alt)) target = alt;
                }
                // 自签证书点继续后 WebView 会重发请求，附加头会丢；URL 上也带一张通行证
                final String t = target.indexOf("k=") < 0
                        ? target + (target.indexOf("?") >= 0 ? "&" : "?") + "k=" + YJ_APP_KEY
                        : target;
                runOnUiThread(new Runnable() {
                    public void run() {
                        yj.loadUrl(t, fhdr);
                    }
                });
            }
        }, "yj-probe").start();
    }

    /** 收起那层：先把页面卸载（网页那边会顺手把按住的键全松开），再回到燧镜页面。 */
    private void closeYuanJing() {
        yjGyroStop();          // 传感器别留在后台空转
        yjLoaded = null;
        try {
            if (yj != null) yj.loadUrl("about:blank");
        } catch (Exception ignored) {
        }
        if (yjWrap != null) yjWrap.setVisibility(View.GONE);
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        yjFullscreen(false);
        // 退出遥控就回到燧镜自己的规矩：跟系统设置走
        setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
    }

    private boolean yjOpen() {
        return yjWrap != null && yjWrap.getVisibility() == View.VISIBLE;
    }

    /** 遥控要的是整块画面：进这一层就把状态栏收掉，退出去再放回来。 */
    private void yjFullscreen(boolean on) {
        yjFull = on;
        Window w = getWindow();
        if (on) {
            w.addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
            if (Build.VERSION.SDK_INT >= 28) {
                WindowManager.LayoutParams lp = w.getAttributes();
                lp.layoutInDisplayCutoutMode =
                        WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
                w.setAttributes(lp);      // 刘海屏也顶满，页面自己按 safe-area 躲开
            }
        } else {
            w.clearFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
        }
        yjBars(on);
    }

    /** 状态栏和导航栏一起收掉：打游戏时手指贴着边划，碰到返回/主页就跳出去了。
     *  用「划一下临时叫出来」的粘性全屏，紧急情况从边上滑一下还能摸到系统栏。 */
    private void yjBars(boolean hide) {
        View d = getWindow().getDecorView();
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController c = d.getWindowInsetsController();
            if (c == null) return;
            if (hide) {
                c.hide(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                c.setSystemBarsBehavior(
                        WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            } else {
                c.show(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
            }
        } else {
            int f = d.getSystemUiVisibility();
            if (hide) {
                f |= View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY;
            } else {
                f &= ~(View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
            }
            d.setSystemUiVisibility(f);
        }
    }

    @Override
    public void onWindowFocusChanged(boolean has) {
        super.onWindowFocusChanged(has);
        // 拉过通知栏、切后台再回来，系统会把状态栏还回来，这里补收一次
        if (has && yjFull) yjBars(true);
    }

    // ------------------------------------------------------------ 陀螺仪 / 震动
    private void yjGyroStart() {
        if (yjSm == null || yjRotSensor == null || yjGyroOn) return;
        yjGyroHasLast = false;
        synchronized (yjGyroLock) {
            yjGyroAccX = 0;
            yjGyroAccY = 0;
        }
        yjSm.registerListener(yjSensor, yjRotSensor, SensorManager.SENSOR_DELAY_GAME);
        yjGyroOn = true;
    }

    private void yjGyroStop() {
        if (yjSm == null || !yjGyroOn) return;
        try {
            yjSm.unregisterListener(yjSensor);
        } catch (Exception ignored) {
        }
        yjGyroOn = false;
        yjGyroHasLast = false;
        synchronized (yjGyroLock) {
            yjGyroAccX = 0;
            yjGyroAccY = 0;
        }
    }

    private static float wrapPi(float a) {
        while (a > Math.PI) a -= 2 * Math.PI;
        while (a < -Math.PI) a += 2 * Math.PI;
        return a;
    }

    /** 把手机姿态的变化量按屏幕方向换成「横 / 纵」两个方向 */
    private final SensorEventListener yjSensor = new SensorEventListener() {
        @Override
        public void onSensorChanged(SensorEvent e) {
            if (!yjGyroOn) return;
            float dx, dy;
            if (e.sensor.getType() == Sensor.TYPE_GYROSCOPE) {
                // 只有角速度：按 60Hz 估一个积分步长
                dx = -e.values[1] * 0.016f;
                dy = -e.values[0] * 0.016f;
            } else {
                float[] r = new float[9];
                float[] ang = new float[3];
                SensorManager.getRotationMatrixFromVector(r, e.values);
                SensorManager.getOrientation(r, ang);
                if (!yjGyroHasLast) {
                    yjGyroLast[0] = ang[0];
                    yjGyroLast[1] = ang[1];
                    yjGyroHasLast = true;
                    return;
                }
                dx = wrapPi(ang[0] - yjGyroLast[0]);
                dy = ang[1] - yjGyroLast[1];
                yjGyroLast[0] = ang[0];
                yjGyroLast[1] = ang[1];
            }

            // 手抖挡掉，猛甩也限一下，免得一帧跳半个屏
            if (Math.abs(dx) < 0.0006f) dx = 0;
            if (Math.abs(dy) < 0.0006f) dy = 0;
            dx = Math.max(-0.08f, Math.min(0.08f, dx));
            dy = Math.max(-0.08f, Math.min(0.08f, dy));
            if (dx == 0 && dy == 0) return;

            int rot = 0;
            try {
                rot = getWindowManager().getDefaultDisplay().getRotation();
            } catch (Exception ignored) {
            }
            float sx, sy;
            switch (rot) {
                case 1: sx = -dy; sy = dx; break;      // 横屏
                case 2: sx = -dx; sy = -dy; break;     // 倒着拿
                case 3: sx = dy; sy = -dx; break;
                default: sx = dx; sy = dy;             // 竖屏
            }
            synchronized (yjGyroLock) {
                yjGyroAccX += sx;
                yjGyroAccY += sy;
                // 网页那边要是卡了几帧，别把攒下的角度全倒出去
                double mag = Math.hypot(yjGyroAccX, yjGyroAccY);
                if (mag > 0.6) {
                    yjGyroAccX = yjGyroAccX / mag * 0.6;
                    yjGyroAccY = yjGyroAccY / mag * 0.6;
                }
            }
        }

        @Override
        public void onAccuracyChanged(Sensor s, int a) {
        }
    };

    private void yjVibrate(int ms) {
        yjVibrate(ms, -1);
    }

    /** amp < 0 表示用系统默认振幅（老页面只传时长，仍能震）。 */
    private void yjVibrate(int ms, int amp) {
        try {
            if (ms <= 0) ms = 15;
            if (ms > 60) ms = 60;
            if (amp < 0) amp = VibrationEffect.DEFAULT_AMPLITUDE;
            if (amp > 255) amp = 255;
            Vibrator v;
            if (Build.VERSION.SDK_INT >= 31) {
                VibratorManager vm = (VibratorManager) getSystemService(Context.VIBRATOR_MANAGER_SERVICE);
                if (vm == null) return;
                v = vm.getDefaultVibrator();
            } else {
                v = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
            }
            if (v == null || !v.hasVibrator()) return;
            if (Build.VERSION.SDK_INT >= 26) {
                v.vibrate(VibrationEffect.createOneShot(ms, amp));
            } else {
                v.vibrate(ms);
            }
        } catch (Exception ignored) {
        }
    }

    private void yjSetup(boolean cancelable) {
        SharedPreferences p = yjPref();
        LinearLayout box2 = new LinearLayout(this);
        box2.setOrientation(LinearLayout.VERTICAL);
        box2.setPadding(dp(18), dp(18), dp(18), dp(18));

        TextView tip = new TextView(this);
        tip.setText("电脑上打开燧镜 → 主页「远镜」→ 启用，然后把那张码用手机扫一下。\n"
                + "扫过就不用再填了；手填就填整条链接，或者电脑 IP + 端口。");
        tip.setTextSize(13);
        box2.addView(tip);

        final EditText urlIn = new EditText(this);
        urlIn.setHint("整条链接（扫码后自动填，可留空）");
        urlIn.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        String u = p.getString("url", "");
        if (!u.isEmpty()) urlIn.setText(u);
        box2.addView(urlIn);

        final EditText hostIn = new EditText(this);
        hostIn.setHint("192.168.5.11");
        hostIn.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        String h = p.getString("host", "");
        if (!h.isEmpty()) hostIn.setText(h);
        box2.addView(hostIn);

        final EditText portIn = new EditText(this);
        portIn.setHint("8088");
        portIn.setInputType(InputType.TYPE_CLASS_NUMBER);
        portIn.setText(String.valueOf(p.getInt("port", YJ_PORT)));
        box2.addView(portIn);

        new AlertDialog.Builder(this)
                .setTitle("遥控哪台电脑")
                .setView(box2)
                .setPositiveButton("投过来", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        String full = urlIn.getText().toString().trim();
                        String host = hostIn.getText().toString().trim()
                                .replace("https://", "").replace("http://", "").replace("/", "");
                        int pn = YJ_PORT;
                        try {
                            String ps = portIn.getText().toString().trim();
                            if (!ps.isEmpty()) pn = Integer.parseInt(ps);
                        } catch (Exception ignored) {
                        }
                        if (!full.isEmpty()) {
                            yjPref().edit().putString("url", full).putString("host", "").apply();
                            saveYjSlot(full);
                            loadYuanJing();
                        } else if (!host.isEmpty()) {
                            yjPref().edit().putString("url", "").putString("host", host)
                                    .putInt("port", pn).apply();
                            String hp = (host.contains(":") && !host.startsWith("["))
                                    ? "[" + host + "]" : host;
                            saveYjSlot("https://" + hp + ":" + pn + "/");
                            loadYuanJing();
                        }
                    }
                })
                .setNegativeButton(cancelable ? "取消" : "先不投", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        if (!cancelable) closeYuanJing();
                    }
                })
                .show();
    }

    // ------------------------------------------------------------ 连接页
    private void showConnect() {
        web = null;
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor(INK));

        box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20), dp(34), dp(20), dp(30));
        scroll.addView(box, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView title = mkText("连接电脑", 25, FG, true);
        box.addView(title);

        TextView sub = mkText(
                "在家：手机和电脑连同一个 WiFi。在外面：两边都连上自己的 Tailscale。"
                        + "电脑上打开燧镜 → 主页「连接手机」，二维码和 6 位配对码都在那个窗口里。", 13, DIM, false);
        sub.setPadding(0, dp(8), 0, dp(16));
        box.addView(sub);

        status = mkText("还没连上，先点下面那个按钮", 13, NEON, false);
        status.setPadding(0, 0, 0, dp(14));
        box.addView(status);

        Button bDisc = mkBtn("自动发现电脑", true);
        bDisc.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                doDiscover();
            }
        });
        box.addView(bDisc);

        TextView l1 = mkText("或者：自动发现到电脑之后，输电脑上那 6 位配对码", 12, DIM, false);
        l1.setPadding(0, dp(18), 0, dp(6));
        box.addView(l1);

        final EditText edCode = mkInput("6 位配对码", true, 6);
        box.addView(edCode);

        Button bPair = mkBtn("用配对码连", false);
        bPair.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                doPair(edCode.getText().toString().trim());
            }
        });
        box.addView(bPair);

        TextView l2 = mkText("也可以直接扫码，或者手填地址", 12, DIM, false);
        l2.setPadding(0, dp(18), 0, dp(6));
        box.addView(l2);

        Button bQr = mkBtn("扫码（对着电脑上的二维码）", false);
        bQr.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                startActivityForResult(new Intent(MainActivity.this, QrActivity.class), REQ_QR);
            }
        });
        box.addView(bQr);

        Button bYj = mkBtn("看电脑屏幕（远镜）", false);
        bYj.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                startYuanJing(null);
            }
        });
        box.addView(bYj);

        final EditText edUrl = mkInput("例如 192.168.5.11:8848", false, 0);
        edUrl.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        // 把上次用过的地址填进去：真要手点的时候不用重新打字
        String lastAddr = sp.getString("base_lan", "");
        if (lastAddr.isEmpty()) lastAddr = sp.getString("base_wan", "");
        if (!lastAddr.isEmpty()) {
            edUrl.setText(lastAddr.replace("http://", "").replace("https://", "")
                    .replaceAll("/+$", ""));
        }
        edUrl.setPadding(dp(12), dp(10), dp(12), dp(10));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(10);
        box.addView(edUrl, lp);

        Button bGo = mkBtn("直接连这个地址", false);
        bGo.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                doUrl(edUrl.getText().toString().trim());
            }
        });
        box.addView(bGo);

        TextView foot = mkText(
                "连上之后手机上就是燧镜那一整套：电脑状态、文件互传、剪贴板、三角洲情报、"
                        + "还能遥控电脑上的音乐。换电脑或者电脑 IP 变了，按返回键回这个页面重连。",
                12, "#7C928E", false);
        foot.setPadding(0, dp(22), 0, 0);
        foot.setLineSpacing(dp(3), 1f);
        box.addView(foot);

        setPage(scroll);
    }

    // ------------------------------------------------------------ 动作
    private void doDiscover() {
        say("正在找电脑…（先广播，没回应再扫网段，最多十来秒）");
        final String bc = broadcastAddr();
        final String prefix = netPrefix();
        new Thread(new Runnable() {
            public void run() {
                List<Net.Host> hits = Net.discover(2200, bc);
                if (hits.isEmpty() && prefix != null) {
                    uiSay("广播没回应，改为扫描 " + prefix + "1-254 …");
                    hits = Net.scanHttp(prefix, 260);
                }
                final List<Net.Host> hosts = hits;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (hosts.isEmpty()) {
                            say("没找到电脑。检查：两边是不是同一个 WiFi、电脑上「连接手机」开着没、"
                                    + "电脑防火墙有没有放行（那个窗口里有「放行防火墙」按钮）。"
                                    + "实在不行就在下面那格填电脑 IP:端口 直接连。");
                            return;
                        }
                        Net.Host h = hosts.get(0);
                        foundIp = h.ip;
                        foundPort = h.port;
                        String extra = hosts.size() > 1
                                ? "（同网还有 " + (hosts.size() - 1) + " 台，只用了第一台）" : "";
                        say("找到了「" + h.name + "」 " + h.ip + ":" + h.port + extra
                                + "\n现在可以输配对码，或者去扫码。");
                    }
                });
            }
        }).start();
    }

    private void doPair(final String code) {
        if (code.length() != 6) {
            say("配对码是 6 位数字，在电脑那个「连接手机」窗口里看");
            return;
        }
        String ip = foundIp;
        int port = foundPort;
        if (ip == null) {
            // 还没发现到，先看上次连过的地址还在不在
            String saved = sp.getString("base", "");
            if (!saved.isEmpty()) {
                Uri u = Uri.parse(saved);
                if (u.getHost() != null) {
                    ip = u.getHost();
                    port = u.getPort() > 0 ? u.getPort() : 8848;
                }
            }
        }
        if (ip != null) {
            pairWith(ip, port, code);
            return;
        }
        // 一次都没发现过：先自己找一台，找到就接着配，省得用户来回点两次
        say("还不知道电脑在哪，先找一下…");
        final String bc = broadcastAddr();
        final String prefix = netPrefix();
        new Thread(new Runnable() {
            public void run() {
                List<Net.Host> hits = Net.discover(1800, bc);
                if (hits.isEmpty() && prefix != null) hits = Net.scanHttp(prefix, 260);
                if (hits.isEmpty()) {
                    uiSay("没找到电脑。先在下面那格填 IP:端口 点「直接连这个地址」，再点这个按钮");
                    return;
                }
                Net.Host h = hits.get(0);
                pairWith(h.ip, h.port, code);
            }
        }).start();
    }

    private void pairWith(final String ip, final int port, final String code) {
        foundIp = ip;
        foundPort = port;
        say("正在配对…");
        new Thread(new Runnable() {
            public void run() {
                try {
                    String r = Net.get("http://" + ip + ":" + port + "/api/pair?code=" + code, 6000);
                    JSONObject j = new JSONObject(r);
                    if (!j.optBoolean("ok")) {
                        uiSay("配对码不对，或者已经过期了，去电脑上点「换一个」");
                        return;
                    }
                    final String tk = j.optString("token");
                    if (tk == null || tk.isEmpty()) {
                        uiSay("电脑没给回口令，重开一下电脑那边的「连接手机」");
                        return;
                    }
                    final String base = "http://" + ip + ":" + port;
                    runOnUiThread(new Runnable() {
                        public void run() {
                            save(base, tk);
                            openWeb(base, tk);
                        }
                    });
                    rememberHost(base, tk);
                } catch (Exception e) {
                    uiSay("连不上电脑：" + e.getMessage());
                }
            }
        }).start();
    }

    /** 本机网段前缀，例如 192.168.5.（DhcpInfo 里的 int 是小端存的）。 */
    private String netPrefix() {
        try {
            android.net.wifi.WifiManager wm = (android.net.wifi.WifiManager)
                    getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            android.net.DhcpInfo di = wm.getDhcpInfo();
            int ip = di.ipAddress;
            int mask = di.netmask;
            if (ip == 0 || mask == 0) return null;
            int net = ip & mask;
            return ((net & 0xff) + "." + ((net >> 8) & 0xff) + "."
                    + ((net >> 16) & 0xff) + ".");
        } catch (Throwable e) {
            return null;
        }
    }

    private String broadcastAddr() {
        try {
            android.net.wifi.WifiManager wm = (android.net.wifi.WifiManager)
                    getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            android.net.DhcpInfo di = wm.getDhcpInfo();
            int ip = di.ipAddress;
            int mask = di.netmask;
            if (ip == 0 || mask == 0) return null;
            int bc = (ip & mask) | ~mask;
            return ((bc & 0xff) + "." + ((bc >> 8) & 0xff) + "."
                    + ((bc >> 16) & 0xff) + "." + ((bc >> 24) & 0xff));
        } catch (Throwable e) {
            return null;
        }
    }

    private void doUrl(String raw) {
        if (raw.isEmpty()) return;
        String s = raw;
        if (!s.startsWith("http")) s = "http://" + s;
        Uri u = Uri.parse(s);
        String host = u.getHost();
        int port = u.getPort();
        if (port <= 0) port = 8848;
        String tk = u.getQueryParameter("t");
        if (host == null || host.isEmpty()) {
            say("这个地址看不懂，写 IP:端口 就行，比如 192.168.5.11:8848");
            return;
        }
        final String base = "http://" + host + ":" + port;
        if (tk != null && !tk.isEmpty()) {
            save(base, tk);
            rememberHost(base, tk);
            openWeb(base, tk);
            return;
        }
        // 没带口令：先看这台电脑在不在，再提示用配对码
        foundIp = host;
        foundPort = port;
        new Thread(new Runnable() {
            public void run() {
                try {
                    String r = Net.get(base + "/api/info", 5000);
                    JSONObject j = new JSONObject(r);
                    final String nm = j.optString("name", "电脑");
                    uiSay("连上了「" + nm + "」，但它要配对码：上面那格输 6 位数字再点「用配对码连」");
                } catch (Exception e) {
                    uiSay("这台电脑没应答：检查 IP 对不对、燧镜的「连接手机」开着没、"
                            + "电脑防火墙放行了没（那个窗口里有「放行防火墙」按钮）");
                }
            }
        }).start();
    }

    private void onScanned(String text) {
        if (text == null) return;
        String t = text.trim();
        if (t.startsWith("https://") && t.contains("/c/")) {
            startYuanJing(t);      // 远镜的码：直接在这一页盖上遥控画面，不另开页面
            return;
        }
        if (t.startsWith("flint://")) {
            Uri u = Uri.parse(t);
            String h = u.getQueryParameter("h");
            String p = u.getQueryParameter("p");
            String c = u.getQueryParameter("c");
            if (h != null) foundIp = h;
            if (p != null) {
                try {
                    foundPort = Integer.parseInt(p);
                } catch (Exception ignored) {
                }
            }
            if (c != null) {
                doPair(c);
            } else {
                say("这个码没带配对码，改用配对码连一下");
            }
            return;
        }
        if (t.startsWith("http")) {
            Uri u = Uri.parse(t);
            String h = u.getHost();
            int port = u.getPort() > 0 ? u.getPort() : 8848;
            String tk = u.getQueryParameter("t");
            if (h != null && tk != null && !tk.isEmpty()) {
                String nb = "http://" + h + ":" + port;
                save(nb, tk);
                rememberHost(nb, tk);
                openWeb(nb, tk);
            } else {
                say("这个码里没带口令，用配对码连吧");
            }
            return;
        }
        say("扫到的东西不是燧镜的码：" + t.substring(0, Math.min(40, t.length())));
    }

    private void save(String base, String token) {
        SharedPreferences.Editor e = sp.edit()
                .putString("base", base).putString("token", token);
        if (isLanAddr(base)) e.putString("base_lan", base);
        else e.putString("base_wan", base);
        e.apply();
    }

    /** 把这台电脑的名字和身份一起记下：以后它换了 IP，也能自己认回来。 */
    private void save(String base, String token, String name, String devid) {
        SharedPreferences.Editor e = sp.edit()
                .putString("base", base).putString("token", token);
        if (isLanAddr(base)) e.putString("base_lan", base);
        else e.putString("base_wan", base);
        if (name != null && !name.isEmpty()) e.putString("name", name);
        if (devid != null && !devid.isEmpty()) e.putString("devid", devid);
        e.apply();
    }

    // ------------------------------------------------------------ 双地址自动切换
    /**
     * 这个地址算「在家」还是「在外面」：
     * 192.168.x / 10.x / 172.16-31.x 是局域网；100.64-127.x 是 Tailscale 的 CGNAT 段；
     * 其余（公网 IP、域名）都当外网。
     */
    private boolean isLanAddr(String base) {
        try {
            String h = Uri.parse(base).getHost();
            if (h == null || h.isEmpty()) return false;
            if (h.startsWith("192.168.") || h.startsWith("10.")) return true;
            if (h.startsWith("172.")) {
                String[] p = h.split("\\.");
                if (p.length > 1) {
                    int n = Integer.parseInt(p[1]);
                    return n >= 16 && n <= 31;
                }
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    private boolean onWifi() {
        try {
            ConnectivityManager cm = (ConnectivityManager)
                    getSystemService(Context.CONNECTIVITY_SERVICE);
            NetworkInfo ni = cm.getActiveNetworkInfo();
            return ni != null && ni.isConnected()
                    && ni.getType() == ConnectivityManager.TYPE_WIFI;
        } catch (Throwable e) {
            return false;
        }
    }

    /** 另一条地址；没有就返回 null。 */
    private String otherAddr(String base) {
        if (base == null || base.isEmpty()) return null;
        String lan = sp.getString("base_lan", "");
        String wan = sp.getString("base_wan", "");
        if (isLanAddr(base)) return wan.isEmpty() || wan.equals(base) ? null : wan;
        return lan.isEmpty() || lan.equals(base) ? null : lan;
    }

    /**
     * 回到家（连上 WiFi）就把外网地址换回局域网地址；出了门（走流量）就换回外网地址。
     * 只在「当前用的那条」和「该用的那条」不一致时才动，避免来回跳。
     */
    private void maybeSwitchAddr() {
        if (switching) return;
        final String base = curBase;
        final String tk = curToken;
        if (base == null || base.isEmpty() || tk == null || tk.isEmpty()) return;
        final String lan = sp.getString("base_lan", "");
        final String wan = sp.getString("base_wan", "");
        final boolean wifi = onWifi();
        final String to;
        if (wifi && base.equals(wan) && !lan.isEmpty()) to = lan;
        else if (!wifi && base.equals(lan) && !wan.isEmpty()) to = wan;
        else return;
        switching = true;
        new Thread(new Runnable() {
            public void run() {
                boolean ok = false;
                try {
                    ok = sameBox(to, sp.getString("devid", ""), sp.getString("name", ""))
                            && tokenOk(to, tk);
                } catch (Throwable ignored) {
                }
                if (!ok) {
                    switching = false;      // 那条路现在也不通，下次再说
                    return;
                }
                runOnUiThread(new Runnable() {
                    public void run() {
                        switching = false;
                        if (web == null) return;
                        curBase = to;
                        fallbackFrom = null;
                        sp.edit().putString("base", to).apply();
                        web.loadUrl(to + "/?t=" + tk);
                        toast(isLanAddr(to) ? "已切回局域网地址" : "已切到外网地址");
                    }
                });
            }
        }).start();
    }

    /**
     * 打开 App 先自己试三档：上次那个地址 -> 广播 / 扫网段重新找 -> 都不行才让人扫码。
     * 认人优先用电脑给的 id；老版本电脑没 id 就退回比名字。
     */
    private void autoConnect(final String base, final String token) {
        lastAuto = System.currentTimeMillis();
        showConnect();
        final String wantName = sp.getString("name", "");
        final String wantId = sp.getString("devid", "");
        final String lan = sp.getString("base_lan", "");
        final String wan = sp.getString("base_wan", "");
        final boolean wifi = onWifi();
        say(wifi ? "正在连家里的电脑…" : "正在连电脑…");
        final String bc = broadcastAddr();
        final String prefix = netPrefix();
        new Thread(new Runnable() {
            public void run() {
                // 在家先试局域网地址（快），出门直接走外网地址；另一条放后面兜底
                List<String> order = new ArrayList<String>();
                if (wifi && !lan.isEmpty()) addPorts(order, lan);
                if (!wan.isEmpty()) addPorts(order, wan);
                if (!base.isEmpty()) addPorts(order, base);
                if (!lan.isEmpty()) addPorts(order, lan);
                List<String> seen = new ArrayList<String>();
                for (String cand : order) {
                    if (cand == null || cand.isEmpty() || seen.contains(cand)) continue;
                    seen.add(cand);
                    if (!sameBox(cand, wantId, wantName)) continue;
                    if (!tokenOk(cand, token)) {
                        uiSay("这台电脑的口令换了（重装过，或者换了台机器），回电脑上重新扫一下码");
                        return;
                    }
                    final String use = cand;
                    sp.edit().putString("base", use).apply();
                    uiSay("连上了" + (isLanAddr(use) ? "（局域网）" : "（外网）") + "，正在打开…");
                    runOnUiThread(new Runnable() {
                        public void run() {
                            if (status != null) status.setText("已连接：" + use);
                            openWeb(use, token);
                        }
                    });
                    rememberHost(use, token);
                    return;
                }
                uiSay("上次的地址不通了，自动找一下…");
                List<Net.Host> hits = Net.discover(1800, bc);
                if (hits.isEmpty() && prefix != null) hits = Net.scanHttp(prefix, 260);
                Net.Host pick = null;
                int tried = 0;
                for (Net.Host h : hits) {
                    if (tried++ >= 3) break;      // 同网设备多的时候别挨个磨
                    String nb = "http://" + h.ip + ":" + h.port;
                    if (sameBox(nb, wantId, wantName)) {
                        pick = h;
                        break;
                    }
                }
                if (pick != null) {
                    final String nb = "http://" + pick.ip + ":" + pick.port;
                    if (!tokenOk(nb, token)) {
                        uiSay("找到了电脑，但口令对不上（重装过或换了机器），重新扫码或者输配对码");
                        return;
                    }
                    rememberHost(nb, token);   // 拉真实的机器名和 id 落盘，别再存旧的
                    runOnUiThread(new Runnable() {
                        public void run() {
                            openWeb(nb, token);
                        }
                    });
                    return;
                }
                uiSay("没找到" + (wantName.isEmpty() ? "上次那台电脑" : "「" + wantName + "」")
                        + "。扫码，或者用配对码连一下就行。");
            }
        }).start();
    }

    /**
     * 手机页端口会在 8848→8850→8852→8860→8870 之间顺延（被占就往后让），
     * 所以这一组地址要五个端口都试一遍，不然电脑换了个口，手机就一直黑屏。
     * 远镜那条（8088）不动，它不漂。
     */
    private static final int[] PHONE_PORTS = {8848, 8850, 8852, 8860, 8870};

    private static void addPorts(List<String> out, String base) {
        if (base == null || base.isEmpty()) return;
        if (!out.contains(base)) out.add(base);

        String scheme = "http://";
        String rest = base;
        int sep = base.indexOf("://");
        if (sep > 0) {
            scheme = base.substring(0, sep + 3);
            rest = base.substring(sep + 3);
        }
        String host = rest;
        int slash = host.indexOf('/');
        if (slash >= 0) host = host.substring(0, slash);
        int port = -1;
        int colon = host.lastIndexOf(':');
        if (colon > 0 && host.indexOf(']') < 0) {
            try {
                port = Integer.parseInt(host.substring(colon + 1));
            } catch (NumberFormatException ignored) {
            }
            host = host.substring(0, colon);
        }
        if (host.isEmpty()) return;

        boolean phonePage = port < 0;
        for (int p : PHONE_PORTS) {
            if (p == port) phonePage = true;
        }
        if (!phonePage) return;

        for (int p : PHONE_PORTS) {
            String cand = scheme + host + ":" + p;
            if (!out.contains(cand)) out.add(cand);
        }
    }

    /**
     * 光看 /api/info 不足以说明能连：那个接口故意不校验 token（自动发现要用）。
     * 这里带 token 打一次 /api/pull，403 就说明这台电脑的口令已经换了。
     */
    private boolean tokenOk(String base, String token) {
        try {
            org.json.JSONObject j = new org.json.JSONObject(
                    Net.get(base + "/api/pull?t=" + token, 1300));
            return j.optBoolean("ok");
        } catch (Throwable t) {
            return false;
        }
    }

    /** 这个地址后面是不是那台老电脑：有 id 比 id，没有就比名字。 */
    private boolean sameBox(String base, String wantId, String wantName) {
        try {
            JSONObject j = new JSONObject(Net.get(base + "/api/info", 900));
            if (!j.optBoolean("ok")) return false;
            String id = j.optString("id", "");
            String nm = j.optString("name", "");
            if (!wantId.isEmpty() && !id.isEmpty()) return wantId.equals(id);
            if (!wantName.isEmpty() && !nm.isEmpty()) return wantName.equals(nm);
        } catch (Throwable ignored) {
        }
        return false;
    }

    /** 连上之后把这台电脑是谁记下来，下次换 IP 能自己找回来。 */
    private void rememberHost(final String base, final String token) {
        new Thread(new Runnable() {
            public void run() {
                String nm = "";
                String id = "";
                try {
                    JSONObject j = new JSONObject(Net.get(base + "/api/info", 1500));
                    nm = j.optString("name", "");
                    id = j.optString("id", "");
                } catch (Throwable ignored) {
                }
                save(base, token, nm, id);
            }
        }).start();
    }

    // ------------------------------------------------------------ WebView
    private void openWeb(final String base, final String token) {
        curBase = base;
        curToken = token;
        fallbackFrom = null;
        web = new WebView(this);
        WebSettings st = web.getSettings();
        st.setJavaScriptEnabled(true);
        st.setDomStorageEnabled(true);
        st.setDatabaseEnabled(true);
        st.setLoadWithOverviewMode(true);
        st.setUseWideViewPort(true);
        st.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        st.setAllowFileAccess(true);        // 选文件会先抄到缓存，交给网页的是 file://
        st.setAllowContentAccess(true);
        st.setMediaPlaybackRequiresUserGesture(false);
        web.setBackgroundColor(Color.parseColor(INK));
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, String url) {
                if (url.startsWith("http://") || url.startsWith("https://")) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (Exception ignored) {
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView v, int code, String desc, String failingUrl) {
                if (failingUrl == null || !failingUrl.startsWith("http")) return;
                if (failingUrl.contains("/api/")) return;   // 接口偶尔失败正常，别把人踢回首页
                String main = null;
                try {
                    main = v.getUrl();
                } catch (Exception ignored) {
                }
                if (main != null && !main.equals(failingUrl) && !main.equals(failingUrl + "/")) return;
                // 这条地址不通就先换另一条（在家用局域网、在外用外网），换过一次还不行再退回连接页
                final String alt = otherAddr(curBase);
                if (alt != null && !alt.equals(fallbackFrom)) {
                    fallbackFrom = curBase;
                    toast(isLanAddr(alt) ? "换局域网地址试试…" : "换外网地址试试…");
                    curBase = alt;
                    sp.edit().putString("base", alt).apply();
                    v.loadUrl(alt + "/?t=" + curToken);
                    return;
                }
                toast("连不上电脑，回到连接页重新连一下");
                v.postDelayed(new Runnable() {
                    public void run() {
                        backToConnect();
                    }
                }, 600);
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb,
                                             FileChooserParams params) {
                fileCb = cb;
                // 用系统的「文件」选择器：不限类型，安装包、压缩包、任何文件都能挑
                // params.createIntent() 在很多 ROM 上只会弹出图片/视频，apk 根本看不到
                try {
                    Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                    pick.addCategory(Intent.CATEGORY_OPENABLE);
                    pick.setType("*/*");
                    pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                    startActivityForResult(pick, REQ_FILE);
                    return true;
                } catch (Exception e) {
                    try {
                        startActivityForResult(params.createIntent(), REQ_FILE);
                        return true;
                    } catch (Exception e2) {
                        fileCb = null;
                        return false;
                    }
                }
            }
        });

        web.addJavascriptInterface(new Object() {
            @android.webkit.JavascriptInterface
            public void openDownloads() {
                runOnUiThread(new Runnable() {
                    public void run() {
                        openDownloadsFolder();
                    }
                });
            }

            @android.webkit.JavascriptInterface
            public void openConnect() {
                runOnUiThread(new Runnable() {
                    public void run() {
                        backToConnect();
                    }
                });
            }

            /** 网页上点「遥控」图标就走这里：把远镜盖到当前页面上，不换页面。 */
            @android.webkit.JavascriptInterface
            public void startYuanJing(final String url) {
                runOnUiThread(new Runnable() {
                    public void run() {
                        MainActivity.this.startYuanJing(url);
                    }
                });
            }

            @android.webkit.JavascriptInterface
            public void closeYuanJing() {
                runOnUiThread(new Runnable() {
                    public void run() {
                        MainActivity.this.closeYuanJing();
                    }
                });
            }
        }, "FlintNative");

        web.setDownloadListener(new android.webkit.DownloadListener() {
            public void onDownloadStart(String url, String ua, String cd, String mime, long len) {
                try {
                    DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
                    DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
                    String name = fileNameOf(url, cd, mime);
                    req.setTitle(name);
                    req.setMimeType(mime);
                    // 落到手机公共「下载」文件夹，文件管理器里才看得到
                    req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
                    req.setNotificationVisibility(
                            DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                    dm.enqueue(req);
                    toast("开始下载：" + name +
                          "\n存到手机的「下载」文件夹，下完点通知栏就能打开或安装");
                } catch (Exception e) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                    } catch (Exception ignored) {
                    }
                }
            }
        });

        setPage(web);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        web.loadUrl(base + "/?t=" + token);

        // 连上之后顺手确认一下对面还在，不在就提示
        new Thread(new Runnable() {
            public void run() {
                try {
                    Net.get(base + "/api/info", 4000);
                } catch (Exception e) {
                    uiSay("电脑那头没应答，可能服务关了或者换了 IP");
                }
            }
        }).start();
    }

    /** 取真实文件名：中文名以前会被 ASCII 兜底压成 "_v1.0.5.apk"，装得上但名字难看。 */
    private String fileNameOf(String url, String cd, String mime) {
        String name = "";
        try {
            String q = Uri.parse(url).getQueryParameter("name");
            if (q != null) name = q;
        } catch (Exception ignored) {
        }
        if (name.isEmpty() && cd != null) {
            int i = cd.indexOf("filename*=UTF-8''");
            if (i >= 0) {
                String enc = cd.substring(i + 18);
                int semi = enc.indexOf(';');
                if (semi >= 0) enc = enc.substring(0, semi);
                try {
                    name = java.net.URLDecoder.decode(enc.trim(), "UTF-8");
                } catch (Exception ignored) {
                }
            }
            if (name.isEmpty()) {
                int j = cd.indexOf("filename=\"");
                if (j >= 0) {
                    String rest = cd.substring(j + 10);
                    int end = rest.indexOf('"');
                    if (end > 0) name = rest.substring(0, end);
                }
            }
        }
        if (name.trim().isEmpty()) {
            name = android.webkit.URLUtil.guessFileName(url, cd, mime);
        }
        return name;
    }

    private void openDownloadsFolder() {
        try {
            startActivity(new Intent(DownloadManager.ACTION_VIEW_DOWNLOADS));
            return;
        } catch (Exception ignored) {
        }
        try {
            Intent i2 = new Intent(Intent.ACTION_VIEW,
                    Uri.parse("content://com.android.externalstorage.documents/document/primary%3ADownload"));
            i2.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivity(i2);
            return;
        } catch (Exception ignored) {
        }
        toast("没找到文件管理器，去「文件管理」里看“下载”目录");
    }

    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req == REQ_QR) {
            if (res == RESULT_OK && data != null) {
                onScanned(data.getStringExtra("text"));
            }
            return;
        }
        if (req == REQ_FILE) {
            if (fileCb == null) return;
            Uri[] out = null;
            if (res == RESULT_OK && data != null) {
                out = copyToCache(data);
            }
            if (out == null || out.length == 0) {
                toast("没拿到你选的文件，换个文件管理器再选一次");
            } else {
                long all = 0;
                for (Uri u : out) {
                    try {
                        all += new File(u.getPath()).length();
                    } catch (Exception ignored) {
                    }
                }
                toast("已选 " + out.length + " 个，" + human(all) + "，开始上传…");
            }
            fileCb.onReceiveValue(out);
            fileCb = null;
        }
    }

    /** 系统选择器给的是 content://，直接交给 WebView 在不少 ROM 上读出来是 0 字节，
     *  表现就是「选完文件点确定，页面一点反应都没有，电脑也收不到」。
     *  所以先抄一份到 App 私有缓存，再拿 file:// 交给网页，哪个 ROM 都认。 */
    private Uri[] copyToCache(Intent data) {
        ArrayList<Uri> srcs = new ArrayList<>();
        try {
            ClipData cd = data.getClipData();
            if (cd != null) {
                for (int i = 0; i < cd.getItemCount(); i++) srcs.add(cd.getItemAt(i).getUri());
            } else if (data.getData() != null) {
                srcs.add(data.getData());
            }
        } catch (Exception ignored) {
        }
        File dir = new File(getCacheDir(), "pick");
        if (!dir.exists() && !dir.mkdirs()) return null;
        ArrayList<Uri> out = new ArrayList<>();
        for (Uri u : srcs) {
            try {
                String name = pickName(u);
                if (name == null || name.trim().isEmpty()) name = "file";
                name = name.replace("\\", "_").replace("/", "_").replace(":", "_");
                if (name.length() > 90) name = name.substring(name.length() - 90);
                File dst = new File(dir, name);
                if (dst.exists() && !dst.delete()) continue;
                InputStream in = getContentResolver().openInputStream(u);
                if (in == null) continue;
                FileOutputStream fos = new FileOutputStream(dst);
                try {
                    byte[] buf = new byte[8192];
                    int n;
                    while ((n = in.read(buf)) > 0) fos.write(buf, 0, n);
                } finally {
                    try {
                        fos.close();
                    } catch (Exception ignored) {
                    }
                    try {
                        in.close();
                    } catch (Exception ignored) {
                    }
                }
                if (dst.length() <= 0) {   // 读出来是空的就当没选，别让网页传个 0 字节
                    dst.delete();
                    continue;
                }
                out.add(Uri.fromFile(dst));
            } catch (Exception ignored) {
            }
        }
        return out.isEmpty() ? null : out.toArray(new Uri[0]);
    }

    /** 从 content:// 里问出真实文件名，中文名也能保住。 */
    private String pickName(Uri u) {
        if ("content".equals(u.getScheme())) {
            Cursor c = null;
            try {
                c = getContentResolver().query(u, null, null, null, null);
                if (c != null && c.moveToFirst()) {
                    int i = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                    if (i >= 0) {
                        String s = c.getString(i);
                        if (s != null && !s.trim().isEmpty()) return s;
                    }
                }
            } catch (Exception ignored) {
            } finally {
                if (c != null) c.close();
            }
        }
        String p = u.getLastPathSegment();
        if (p != null && !p.startsWith("primary")) {
            int slash = p.lastIndexOf('/');
            return slash >= 0 ? p.substring(slash + 1) : p;
        }
        return null;
    }

    private String human(long b) {
        if (b < 1024) return b + " B";
        if (b < 1024L * 1024) return String.format("%.0f KB", b / 1024.0);
        if (b < 1024L * 1024 * 1024) return String.format("%.1f MB", b / 1048576.0);
        return String.format("%.2f GB", b / 1073741824.0);
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent e) {
        // 遥控画面上按返回：收起那层就回到原页面，不退出、不重连
        if (keyCode == KeyEvent.KEYCODE_BACK && yjOpen()) {
            closeYuanJing();
            return true;
        }
        if (keyCode == KeyEvent.KEYCODE_BACK && web != null) {
            web.evaluateJavascript(
                    "(function(){var p=document.querySelector('.page.on');return p?p.id:'pg0';})()",
                    new ValueCallback<String>() {
                        public void onReceiveValue(String v) {
                            if (v != null && v.contains("pg0")) askExit();
                            else web.evaluateJavascript("try{gotoPage(0)}catch(e){}", null);
                        }
                    });
            return true;
        }
        return super.onKeyDown(keyCode, e);
    }

    /**
     * 断线时走这里：收掉网页、回到连接页。
     * 配对信息留着，两条地址也留着 —— 有凭证就自己接着重连，不让人手填地址和配对码。
     */
    private void backToConnect() {
        try {
            if (web != null) {
                web.loadUrl("about:blank");
                web = null;
            }
        } catch (Exception ignored) {
        }
        curBase = null;
        fallbackFrom = null;
        showConnect();
        final String tk = sp.getString("token", "");
        if (tk == null || tk.isEmpty() || retrying) return;
        retrying = true;
        say("掉线了，换条路再试…");
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            public void run() {
                retrying = false;
                String last = sp.getString("base_lan", "");
                if (last.isEmpty()) last = "";
                autoConnect(last, tk);
            }
        }, 1200);
    }

    private void askExit() {
        AlertDialog.Builder b = new AlertDialog.Builder(this);
        b.setTitle("要走了？");
        b.setItems(new CharSequence[]{"退出 App", "重新连接别的电脑"}, new DialogInterface.OnClickListener() {
            public void onClick(DialogInterface d, int which) {
                if (which == 0) {
                    finish();
                } else {
                    web = null;
                    sp.edit().remove("base").remove("token").apply();
                    showConnect();
                }
            }
        });
        b.show();
    }

    @Override
    protected void onPause() {
        yjGyroStop();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        yjGyroStop();
        stopNetWatch();
        if (yj != null) {
            try {
                yj.loadUrl("about:blank");
            } catch (Exception ignored) {
            }
            yj.destroy();
            yj = null;
        }
        if (web != null) {
            web.loadUrl("about:blank");
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
