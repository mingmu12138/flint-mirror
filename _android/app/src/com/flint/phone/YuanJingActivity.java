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
import android.net.http.SslError;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * 燧镜手机版里的第二个功能：远镜（手机看电脑）。
 *
 * 同一个 APK、同一个包名，这里只是一个 WebView 壳：
 * 1) 记住上次那条链接（带连接码和 token），下次直接进；
 * 2) 自签证书直接放行；
 * 3) 全屏常亮。
 */
public class YuanJingActivity extends Activity {

    private static final String PREF = "yuanjing";
    private static final String KEY_HOST = "host";
    private static final String KEY_PORT = "port";
    private static final String KEY_URL = "url";
    private static final int DEFAULT_PORT = 8088;

    // 电脑端只认带这个头的请求；和 core/config.py 的 APP_KEY 必须一致
    private static final String APP_KEY = "yj-app-d41f7c82a6";
    private static final String APP_HDR = "X-YJ-App";

    private WebView web;
    private FrameLayout root;
    private SharedPreferences sp;
    private TextView gear;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        sp = getSharedPreferences(PREF, MODE_PRIVATE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        String direct = getIntent() == null ? null : getIntent().getStringExtra("url");
        if (direct != null && direct.trim().length() > 0) {
            sp.edit().putString(KEY_URL, direct.trim()).apply();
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

        setContentView(root);
        hideBars();

        if (sp.getString(KEY_URL, "").length() == 0 && sp.getString(KEY_HOST, "").length() == 0) {
            showSetup(false);
        } else {
            load();
        }
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    private String url() {
        String full = sp.getString(KEY_URL, "");
        if (full.length() > 0) return full;
        String host = sp.getString(KEY_HOST, "");
        int port = sp.getInt(KEY_PORT, DEFAULT_PORT);
        if (host.contains(":") && !host.startsWith("[")) host = "[" + host + "]";
        return "https://" + host + ":" + port + "/";
    }

    private void load() {
        String full = sp.getString(KEY_URL, "");
        if (full.length() == 0 && sp.getString(KEY_HOST, "").length() == 0) {
            showSetup(false);
            return;
        }
        java.util.Map<String, String> hdr = new java.util.HashMap<String, String>();
        hdr.put(APP_HDR, APP_KEY);
        web.loadUrl(url(), hdr);
    }

    private void showSetup(boolean cancelable) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int p = dp(18);
        box.setPadding(p, p, p, p);

        TextView tip = new TextView(this);
        tip.setText("在电脑上打开燧镜 → 模组页 → 远镜 → 启用，再用这里扫那张码。\n"
                + "扫码会自动填好；手填就填电脑的 IP 和端口。");
        tip.setTextSize(13);
        box.addView(tip);

        final EditText urlIn = new EditText(this);
        urlIn.setHint("整条链接（扫码后自动填，可留空）");
        urlIn.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        String u = sp.getString(KEY_URL, "");
        if (u.length() > 0) urlIn.setText(u);
        box.addView(urlIn);

        final EditText hostIn = new EditText(this);
        hostIn.setHint("192.168.5.11");
        hostIn.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        String h = sp.getString(KEY_HOST, "");
        if (h.length() > 0) hostIn.setText(h);
        box.addView(hostIn);

        final EditText portIn = new EditText(this);
        portIn.setHint("8089");
        portIn.setInputType(InputType.TYPE_CLASS_NUMBER);
        portIn.setText(String.valueOf(sp.getInt(KEY_PORT, DEFAULT_PORT)));
        box.addView(portIn);

        AlertDialog.Builder b = new AlertDialog.Builder(this)
                .setTitle("连接哪台电脑（远镜）")
                .setView(box)
                .setPositiveButton("连接", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        String full = urlIn.getText().toString().trim();
                        String host = hostIn.getText().toString().trim()
                                .replace("https://", "").replace("http://", "").replace("/", "");
                        String port = portIn.getText().toString().trim();
                        int pn = DEFAULT_PORT;
                        try { if (port.length() > 0) pn = Integer.parseInt(port); } catch (Exception e) {}
                        if (full.length() > 0) {
                            sp.edit().putString(KEY_URL, full).apply();
                        } else {
                            if (host.length() == 0) return;
                            sp.edit().putString(KEY_URL, "").putString(KEY_HOST, host).putInt(KEY_PORT, pn).apply();
                        }
                        load();
                    }
                })
                .setNegativeButton(cancelable ? "取消" : "退出", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        if (!cancelable) finish();
                    }
                });
        if (cancelable) {
            b.setNeutralButton("重新加载", new DialogInterface.OnClickListener() {
                public void onClick(DialogInterface d, int w) { load(); }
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