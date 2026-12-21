package com.flint.phone;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** 找电脑、跟电脑说话。电脑那边在 8849 上等一句 FLINT? 就回自己的地址。 */
public class Net {

    public static class Host {
        public String name = "电脑";
        public String ip = "";
        public int port = 8848;
    }

    private static Host fromJson(String s) {
        try {
            JSONObject j = new JSONObject(s);
            if (!"flint".equals(j.optString("app"))) return null;
            Host h = new Host();
            h.name = j.optString("name", "电脑");
            h.port = j.optInt("port", 8848);
            return h;
        } catch (Throwable e) {
            return null;
        }
    }

    /**
     * 广播找电脑：255.255.255.255 和子网定向广播各发几轮，边发边收。
     * 只发一次很容易丢包，之前就是这么漏的。
     */
    public static List<Host> discover(int waitMs, String bcAddr) {
        List<Host> out = new ArrayList<Host>();
        DatagramSocket sock = null;
        try {
            sock = new DatagramSocket();
            sock.setBroadcast(true);
            sock.setSoTimeout(120);
            byte[] probe = "FLINT?".getBytes("UTF-8");
            long end = System.currentTimeMillis() + waitMs;
            long nextShot = 0;
            while (System.currentTimeMillis() < end) {
                long now = System.currentTimeMillis();
                if (now >= nextShot) {
                    try {
                        sock.send(new DatagramPacket(probe, probe.length,
                                InetAddress.getByName("255.255.255.255"), 8849));
                    } catch (Exception ignored) {
                    }
                    if (bcAddr != null && !bcAddr.isEmpty()) {
                        try {
                            sock.send(new DatagramPacket(probe, probe.length,
                                    InetAddress.getByName(bcAddr), 8849));
                        } catch (Exception ignored) {
                        }
                    }
                    nextShot = now + 700;
                }
                try {
                    byte[] buf = new byte[512];
                    DatagramPacket p = new DatagramPacket(buf, buf.length);
                    sock.receive(p);
                    String s = new String(buf, 0, p.getLength(), "UTF-8");
                    Host h = fromJson(s);
                    if (h == null) continue;
                    h.ip = p.getAddress().getHostAddress();
                    boolean dup = false;
                    for (Host x : out) if (x.ip.equals(h.ip)) dup = true;
                    if (!dup) out.add(h);
                } catch (SocketTimeoutException te) {
                    // 时间没到，继续等下一包
                }
            }
        } catch (Exception ignored) {
            // 广播被挡住就返回空，上层还有网段扫描兜底
        } finally {
            if (sock != null) sock.close();
        }
        return out;
    }

    /**
     * 兜底：直接扫本网段的 8848 端口。
     * UDP 广播被防火墙或路由器挡住时，这条路走 TCP，只要电脑那头的 HTTP 开着就能找到。
     */
    public static List<Host> scanHttp(String prefix, final int timeoutMs) {
        final List<Host> out = Collections.synchronizedList(new ArrayList<Host>());
        if (prefix == null || prefix.isEmpty()) return out;
        final CountDownLatch latch = new CountDownLatch(254);
        ExecutorService pool = Executors.newFixedThreadPool(24);
        for (int i = 1; i <= 254; i++) {
            final String ip = prefix + i;
            pool.execute(new Runnable() {
                public void run() {
                    try {
                        Host h = fromJson(get("http://" + ip + ":8848/api/info", timeoutMs));
                        if (h != null) {
                            h.ip = ip;
                            out.add(h);
                        }
                    } catch (Throwable ignored) {
                    } finally {
                        latch.countDown();
                    }
                }
            });
        }
        try {
            latch.await(timeoutMs / 1000 + 3, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
        }
        pool.shutdownNow();
        return out;
    }

    public static String get(String url, int timeoutMs) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(timeoutMs);
        c.setReadTimeout(timeoutMs);
        c.setUseCaches(false);
        c.setRequestProperty("Accept", "application/json");
        c.setRequestProperty("Connection", "close");
        try {
            InputStream in = c.getInputStream();
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            byte[] b = new byte[4096];
            int n;
            while ((n = in.read(b)) > 0) bo.write(b, 0, n);
            in.close();
            return new String(bo.toByteArray(), "UTF-8");
        } finally {
            c.disconnect();
        }
    }
}
