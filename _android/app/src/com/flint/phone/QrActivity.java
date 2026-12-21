package com.flint.phone;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.ImageFormat;
import android.graphics.SurfaceTexture;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.media.Image;
import android.media.ImageReader;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Size;
import android.view.Gravity;
import android.view.Surface;
import android.view.TextureView;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.TextView;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.Result;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.List;

/** 对着电脑上的二维码扫一下就完事。只做 QR，够用且快。 */
public class QrActivity extends Activity {

    private TextureView tv;
    private TextView hint;
    private CameraDevice cam;
    private CameraCaptureSession sess;
    private ImageReader reader;
    private HandlerThread ht;
    private Handler hd;
    private int sensorRot;
    private volatile boolean busy;
    private boolean done;

    private final QRCodeReader zx = new QRCodeReader();

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(0xFF05080C);

        tv = new TextureView(this);
        root.addView(tv, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // 中间一个方框，提示对着这里扫
        View box = new View(this);
        android.graphics.drawable.GradientDrawable g =
                new android.graphics.drawable.GradientDrawable();
        g.setStroke(dp(2), 0xFF2CF0C0);
        g.setCornerRadius(dp(16));
        g.setColor(0x00000000);
        box.setBackground(g);
        FrameLayout.LayoutParams bl = new FrameLayout.LayoutParams(dp(260), dp(260));
        bl.gravity = Gravity.CENTER;
        root.addView(box, bl);

        hint = new TextView(this);
        hint.setText("把电脑上那个二维码放进框里");
        hint.setTextColor(0xFFDDF6EE);
        hint.setTextSize(14);
        FrameLayout.LayoutParams hl = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hl.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        hl.bottomMargin = dp(96);
        root.addView(hint, hl);

        Button close = new Button(this);
        close.setText("不扫了");
        close.setAllCaps(false);
        close.setTextColor(0xFFDDF6EE);
        close.setBackgroundColor(0x22FFFFFF);
        FrameLayout.LayoutParams cl = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cl.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        cl.bottomMargin = dp(28);
        close.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                finish();
            }
        });
        root.addView(close, cl);

        setContentView(root);
        tv.setSurfaceTextureListener(lis);

        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, 1);
        } else if (tv.isAvailable()) {
            startCamera();
        }
    }

    private int dp(float v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] res) {
        super.onRequestPermissionsResult(req, perms, res);
        if (req == 1 && res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED) {
            // 用户同意后再起相机
            if (tv.isAvailable()) startCamera();
            else tv.setSurfaceTextureListener(lis);
        } else if (req == 1) {
            hint.setText("没给相机权限，扫不了码。先用手输配对码，或者去系统设置里给权限。");
        }
    }

    private final TextureView.SurfaceTextureListener lis = new TextureView.SurfaceTextureListener() {
        public void onSurfaceTextureAvailable(SurfaceTexture s, int w, int h) {
            startCamera();
        }

        public void onSurfaceTextureSizeChanged(SurfaceTexture s, int w, int h) {
        }

        public boolean onSurfaceTextureDestroyed(SurfaceTexture s) {
            return true;
        }

        public void onSurfaceTextureUpdated(SurfaceTexture s) {
        }
    };

    private void startCamera() {
        try {
            CameraManager cm = (CameraManager) getSystemService(Context.CAMERA_SERVICE);
            String id = null;
            for (String c : cm.getCameraIdList()) {
                Integer face = cm.getCameraCharacteristics(c)
                        .get(CameraCharacteristics.LENS_FACING);
                if (face != null && face == CameraCharacteristics.LENS_FACING_BACK) {
                    id = c;
                    break;
                }
            }
            if (id == null) id = cm.getCameraIdList()[0];
            Integer rot = cm.getCameraCharacteristics(id)
                    .get(CameraCharacteristics.SENSOR_ORIENTATION);
            sensorRot = rot == null ? 0 : rot;

            ht = new HandlerThread("qr");
            ht.start();
            hd = new Handler(ht.getLooper());

            Size size = pickSize(cm, id);
            reader = ImageReader.newInstance(size.getWidth(), size.getHeight(),
                    ImageFormat.YUV_420_888, 2);
            reader.setOnImageAvailableListener(new ImageReader.OnImageAvailableListener() {
                public void onImageAvailable(ImageReader r) {
                    Image img;
                    try {
                        img = r.acquireLatestImage();
                    } catch (Exception e) {
                        return;
                    }
                    if (img == null) return;
                    try {
                        if (!busy && !done) {
                            busy = true;
                            try {
                                tryDecode(img);
                            } finally {
                                busy = false;
                            }
                        }
                    } finally {
                        img.close();
                    }
                }
            }, hd);

            if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
                tv.setSurfaceTextureListener(lis);
                return;
            }
            cm.openCamera(id, new CameraDevice.StateCallback() {
                public void onOpened(CameraDevice c) {
                    cam = c;
                    openSession();
                }

                public void onDisconnected(CameraDevice c) {
                    c.close();
                    cam = null;
                }

                public void onError(CameraDevice c, int code) {
                    c.close();
                    cam = null;
                    runOnUiThread(new Runnable() {
                        public void run() {
                            hint.setText("相机打不开（" + code + "），用手输配对码吧");
                        }
                    });
                }
            }, hd);
        } catch (Exception e) {
            hint.setText("相机起不来：" + e.getMessage());
        }
    }

    private Size pickSize(CameraManager cm, String id) throws CameraAccessException {
        android.hardware.camera2.params.StreamConfigurationMap m =
                cm.getCameraCharacteristics(id)
                        .get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        Size best = null;
        if (m != null) {
            Size[] all = m.getOutputSizes(ImageFormat.YUV_420_888);
            if (all != null) {
                for (Size s : all) {
                    int px = s.getWidth() * s.getHeight();
                    // 720p 附近最合适：够清楚，解码也不算慢
                    if (px <= 1280 * 720) {
                        if (best == null || px > best.getWidth() * best.getHeight()) best = s;
                    }
                }
            }
        }
        return best != null ? best : new Size(640, 480);
    }

    private void openSession() {
        try {
            SurfaceTexture st = tv.getSurfaceTexture();
            if (st == null) return;
            st.setDefaultBufferSize(reader.getWidth(), reader.getHeight());
            Surface prev = new Surface(st);
            List<Surface> targets = new ArrayList<Surface>();
            targets.add(prev);
            targets.add(reader.getSurface());

            final CaptureRequest.Builder bld =
                    cam.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
            bld.addTarget(prev);
            bld.addTarget(reader.getSurface());
            bld.set(CaptureRequest.CONTROL_AF_MODE,
                    CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE);

            cam.createCaptureSession(targets, new CameraCaptureSession.StateCallback() {
                public void onConfigured(CameraCaptureSession s) {
                    sess = s;
                    try {
                        s.setRepeatingRequest(bld.build(), null, hd);
                    } catch (Exception ignored) {
                    }
                }

                public void onConfigureFailed(CameraCaptureSession s) {
                    runOnUiThread(new Runnable() {
                        public void run() {
                            hint.setText("相机没配好，用手输配对码吧");
                        }
                    });
                }
            }, hd);
        } catch (Exception e) {
            runOnUiThread(new Runnable() {
                public void run() {
                    hint.setText("相机出错：" + e.getMessage());
                }
            });
        }
    }

    private void tryDecode(Image img) {
        try {
            ByteBuffer yb = img.getPlanes()[0].getBuffer();
            int w = img.getWidth();
            int h = img.getHeight();
            byte[] data = new byte[w * h];
            yb.get(data);

            EnumMap<DecodeHintType, Object> hints = new EnumMap<DecodeHintType, Object>(DecodeHintType.class);
            hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);

            int[] rots = new int[]{sensorRot, (sensorRot + 90) % 360, (sensorRot + 180) % 360,
                    (sensorRot + 270) % 360};
            for (int r : rots) {
                byte[] rot = rotate(data, w, h, r);
                int rw = (r % 180 == 0) ? w : h;
                int rh = (r % 180 == 0) ? h : w;
                try {
                    BinaryBitmap bmp = new BinaryBitmap(new HybridBinarizer(
                            new com.google.zxing.PlanarYUVLuminanceSource(
                                    rot, rw, rh, 0, 0, rw, rh, false)));
                    Result res = zx.decode(bmp, hints);
                    if (res != null && res.getText() != null) {
                        final String text = res.getText();
                        done = true;
                        runOnUiThread(new Runnable() {
                            public void run() {
                                Intent i = new Intent();
                                i.putExtra("text", text);
                                setResult(RESULT_OK, i);
                                finish();
                            }
                        });
                        return;
                    }
                } catch (Exception ignored) {
                    // 这个角度解不出来，换下一个
                } finally {
                    zx.reset();
                }
            }
        } catch (Exception ignored) {
        }
    }

    private byte[] rotate(byte[] src, int w, int h, int deg) {
        if (deg == 0) return src;
        byte[] out = new byte[src.length];
        int nw = (deg % 180 == 0) ? w : h;
        int nh = (deg % 180 == 0) ? h : w;
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                int nx;
                int ny;
                if (deg == 90) {
                    nx = h - 1 - y;
                    ny = x;
                } else if (deg == 180) {
                    nx = w - 1 - x;
                    ny = h - 1 - y;
                } else {
                    nx = y;
                    ny = w - 1 - x;
                }
                out[ny * nw + nx] = src[y * w + x];
            }
        }
        return out;
    }

    @Override
    protected void onDestroy() {
        try {
            if (sess != null) sess.close();
        } catch (Exception ignored) {
        }
        try {
            if (cam != null) cam.close();
        } catch (Exception ignored) {
        }
        try {
            if (reader != null) reader.close();
        } catch (Exception ignored) {
        }
        if (ht != null) ht.quitSafely();
        super.onDestroy();
    }
}
