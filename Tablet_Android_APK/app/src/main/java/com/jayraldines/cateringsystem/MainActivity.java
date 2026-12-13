package com.jayraldines.cateringsystem;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.MediaScannerConnection;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Base64;
import android.util.Log;
import android.view.View;
import android.webkit.ConsoleMessage;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.Toast;
import androidx.annotation.NonNull;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;
import androidx.webkit.WebViewAssetLoader;
import androidx.webkit.WebViewClientCompat;

import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends AppCompatActivity {
    private static final int PERMISSION_REQ_CODE = 101;
    private static final int FILE_CHOOSER_REQ_CODE = 202;

    private WebView webView;
    private ValueCallback<Uri[]> filePathCallback;
    private Uri cameraImageUri;

    @SuppressLint({"SetJavaScriptEnabled"})
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Hide navigation/status bars for immersive kiosk experience
        getWindow().getDecorView().setSystemUiVisibility(
            View.SYSTEM_UI_FLAG_LAYOUT_STABLE
            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
            | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
            | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
            | View.SYSTEM_UI_FLAG_FULLSCREEN
            | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
        );

        requestAppPermissions();

        webView = new WebView(this);
        webView.setVerticalScrollBarEnabled(true);
        webView.setHorizontalScrollBarEnabled(false);
        webView.setScrollBarStyle(View.SCROLLBARS_INSIDE_OVERLAY);
        webView.setOverScrollMode(View.OVER_SCROLL_IF_CONTENT_SCROLLS);
        setContentView(webView);

        final WebViewAssetLoader assetLoader = new WebViewAssetLoader.Builder()
            .addPathHandler("/assets/", new WebViewAssetLoader.AssetsPathHandler(this))
            .addPathHandler("/animations/", new WebViewAssetLoader.AssetsPathHandler(this))
            .build();

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        String defaultUa = settings.getUserAgentString();
        settings.setUserAgentString((defaultUa != null ? defaultUa : "") + " com.jayraldines.cateringsystem JayraldinesAPK");
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(true);
        settings.setAllowContentAccess(true);
        settings.setAllowFileAccessFromFileURLs(true);
        settings.setAllowUniversalAccessFromFileURLs(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.KITKAT) {
            WebView.setWebContentsDebuggingEnabled(true);
        }

        webView.setWebViewClient(new WebViewClientCompat() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return assetLoader.shouldInterceptRequest(request.getUrl());
            }
        });

        // WebChromeClient to handle console logs and <input type="file">
        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage message) {
                Log.d("JayraldinesWebView", "[" + message.messageLevel() + "] " + message.message()
                        + " -- From line " + message.lineNumber() + " of " + message.sourceId());
                return true;
            }

            @Override
            public boolean onShowFileChooser(WebView webView, ValueCallback<Uri[]> filePathCallback, FileChooserParams fileChooserParams) {
                if (MainActivity.this.filePathCallback != null) {
                    MainActivity.this.filePathCallback.onReceiveValue(null);
                }
                MainActivity.this.filePathCallback = filePathCallback;

                String[] acceptTypes = (fileChooserParams != null) ? fileChooserParams.getAcceptTypes() : null;
                boolean imageOnly = false;
                if (acceptTypes != null && acceptTypes.length > 0) {
                    boolean hasAny = false;
                    boolean allImages = true;
                    for (String t : acceptTypes) {
                        if (t == null || t.trim().isEmpty()) continue;
                        hasAny = true;
                        String lower = t.trim().toLowerCase();
                        if (!lower.startsWith("image/") && !lower.equals(".png") && !lower.equals(".jpg")
                                && !lower.equals(".jpeg") && !lower.equals(".webp") && !lower.equals(".gif")) {
                            allImages = false;
                            break;
                        }
                    }
                    imageOnly = hasAny && allImages;
                }

                Intent contentSelectionIntent = new Intent(Intent.ACTION_GET_CONTENT);
                contentSelectionIntent.addCategory(Intent.CATEGORY_OPENABLE);
                contentSelectionIntent.setType(imageOnly ? "image/*" : "*/*");

                Intent[] intentArray = new Intent[0];
                if (imageOnly) {
                    Intent takePictureIntent = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
                    cameraImageUri = null;
                    try {
                        File cacheDir = new File(getCacheDir(), "camera");
                        if (!cacheDir.exists()) cacheDir.mkdirs();
                        File photoFile = File.createTempFile("photo_" + System.currentTimeMillis(), ".jpg", cacheDir);
                        cameraImageUri = androidx.core.content.FileProvider.getUriForFile(
                            MainActivity.this,
                            getApplicationContext().getPackageName() + ".fileprovider",
                            photoFile
                        );
                        takePictureIntent.putExtra(MediaStore.EXTRA_OUTPUT, cameraImageUri);
                        takePictureIntent.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
                        if (takePictureIntent.resolveActivity(getPackageManager()) != null && cameraImageUri != null) {
                            intentArray = new Intent[]{takePictureIntent};
                        }
                    } catch (Exception e) {
                        e.printStackTrace();
                    }
                } else {
                    cameraImageUri = null;
                }

                Intent chooserIntent = new Intent(Intent.ACTION_CHOOSER);
                chooserIntent.putExtra(Intent.EXTRA_INTENT, contentSelectionIntent);
                chooserIntent.putExtra(Intent.EXTRA_TITLE, imageOnly ? "Select from Gallery or Take Photo" : "Select File (.xlsx / .db)");
                if (intentArray.length > 0) {
                    chooserIntent.putExtra(Intent.EXTRA_INITIAL_INTENTS, intentArray);
                }

                startActivityForResult(chooserIntent, FILE_CHOOSER_REQ_CODE);
                return true;
            }
        });

        // Native file saving and app detection interface
        webView.addJavascriptInterface(new Object() {
            @JavascriptInterface
            public boolean isInstalledApp() {
                return true;
            }

            @JavascriptInterface
            public void saveBase64File(String base64Data, String filename, String mimeType) {
                try {
                    byte[] bytes = Base64.decode(base64Data, Base64.DEFAULT);
                    String finalMime = (mimeType != null && !mimeType.isEmpty()) ? mimeType :
                        filename.endsWith(".pdf") ? "application/pdf" :
                        filename.endsWith(".xlsx") ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" :
                        "application/octet-stream";

                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                        ContentValues values = new ContentValues();
                        values.put(MediaStore.Downloads.DISPLAY_NAME, filename);
                        values.put(MediaStore.Downloads.MIME_TYPE, finalMime);
                        values.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);

                        ContentResolver resolver = getContentResolver();
                        Uri uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                        if (uri != null) {
                            OutputStream os = resolver.openOutputStream(uri);
                            if (os != null) {
                                os.write(bytes);
                                os.flush();
                                os.close();
                            }
                        }
                    } else {
                        File downloads = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
                        if (!downloads.exists()) downloads.mkdirs();
                        File file = new File(downloads, filename);
                        OutputStream os = new FileOutputStream(file);
                        os.write(bytes);
                        os.flush();
                        os.close();
                        MediaScannerConnection.scanFile(MainActivity.this, new String[]{file.getAbsolutePath()}, new String[]{finalMime}, null);
                    }

                    runOnUiThread(() -> Toast.makeText(MainActivity.this, "Saved to Downloads: " + filename, Toast.LENGTH_LONG).show());
                } catch (Exception e) {
                    e.printStackTrace();
                    runOnUiThread(() -> Toast.makeText(MainActivity.this, "Save failed: " + e.getMessage(), Toast.LENGTH_SHORT).show());
                }
            }

            @JavascriptInterface
            public void saveAutoBackup(String base64Data) {
                try {
                    if (base64Data == null || base64Data.isEmpty()) return;
                    byte[] bytes = Base64.decode(base64Data, Base64.DEFAULT);
                    String backupName = "jayraldines_tablet_autobackup.db";
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                        ContentResolver resolver = getContentResolver();
                        String relPath = Environment.DIRECTORY_DOWNLOADS + "/JayraldinesBackup/";
                        try {
                            resolver.delete(
                                MediaStore.Downloads.EXTERNAL_CONTENT_URI,
                                MediaStore.Downloads.DISPLAY_NAME + "=? AND " + MediaStore.Downloads.RELATIVE_PATH + "=?",
                                new String[]{backupName, relPath}
                            );
                        } catch (Exception ignored) {}
                        ContentValues values = new ContentValues();
                        values.put(MediaStore.Downloads.DISPLAY_NAME, backupName);
                        values.put(MediaStore.Downloads.MIME_TYPE, "application/octet-stream");
                        values.put(MediaStore.Downloads.RELATIVE_PATH, relPath);
                        Uri uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                        if (uri != null) {
                            try (OutputStream os = resolver.openOutputStream(uri)) {
                                if (os != null) {
                                    os.write(bytes);
                                    os.flush();
                                }
                            }
                        }
                    } else {
                        File dir = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "JayraldinesBackup");
                        if (!dir.exists()) dir.mkdirs();
                        try (OutputStream os = new FileOutputStream(new File(dir, backupName))) {
                            os.write(bytes);
                            os.flush();
                        }
                    }
                } catch (Exception e) {
                    Log.w("JayraldinesBackup", "Auto-backup failed: " + e.getMessage());
                }
            }

            @JavascriptInterface
            public String loadAutoBackup() {
                try {
                    String backupName = "jayraldines_tablet_autobackup.db";
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                        ContentResolver resolver = getContentResolver();
                        String relPath = Environment.DIRECTORY_DOWNLOADS + "/JayraldinesBackup/";
                        try (android.database.Cursor cursor = resolver.query(
                                MediaStore.Downloads.EXTERNAL_CONTENT_URI,
                                new String[]{MediaStore.Downloads._ID},
                                MediaStore.Downloads.DISPLAY_NAME + "=? AND " + MediaStore.Downloads.RELATIVE_PATH + "=?",
                                new String[]{backupName, relPath},
                                MediaStore.Downloads.DATE_MODIFIED + " DESC")) {
                            if (cursor != null && cursor.moveToFirst()) {
                                long id = cursor.getLong(0);
                                Uri uri = Uri.withAppendedPath(MediaStore.Downloads.EXTERNAL_CONTENT_URI, String.valueOf(id));
                                try (java.io.InputStream is = resolver.openInputStream(uri);
                                     java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream()) {
                                    if (is != null) {
                                        byte[] buf = new byte[8192];
                                        int n;
                                        while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
                                        return Base64.encodeToString(bos.toByteArray(), Base64.NO_WRAP);
                                    }
                                }
                            }
                        }
                    } else {
                        File f = new File(new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "JayraldinesBackup"), backupName);
                        if (f.exists()) {
                            try (java.io.InputStream is = new java.io.FileInputStream(f);
                                 java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream()) {
                                byte[] buf = new byte[8192];
                                int n;
                                while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
                                return Base64.encodeToString(bos.toByteArray(), Base64.NO_WRAP);
                            }
                        }
                    }
                } catch (Exception e) {
                    Log.w("JayraldinesBackup", "Auto-restore failed: " + e.getMessage());
                }
                return "";
            }
        }, "AndroidNative");

        // Load offline standalone kiosk app
        webView.loadUrl("https://appassets.androidplatform.net/assets/index.html");
    }

    private void requestAppPermissions() {
        List<String> permissions = new ArrayList<>();
        permissions.add(Manifest.permission.CAMERA);

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            permissions.add(Manifest.permission.READ_MEDIA_IMAGES);
        } else {
            permissions.add(Manifest.permission.READ_EXTERNAL_STORAGE);
            permissions.add(Manifest.permission.WRITE_EXTERNAL_STORAGE);
        }

        List<String> needed = new ArrayList<>();
        for (String perm : permissions) {
            if (ContextCompat.checkSelfPermission(this, perm) != PackageManager.PERMISSION_GRANTED) {
                needed.add(perm);
            }
        }

        if (!needed.isEmpty()) {
            ActivityCompat.requestPermissions(this, needed.toArray(new String[0]), PERMISSION_REQ_CODE);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == FILE_CHOOSER_REQ_CODE) {
            if (filePathCallback == null) return;
            Uri[] results = null;
            if (resultCode == Activity.RESULT_OK) {
                if (data != null && data.getData() != null) {
                    results = new Uri[]{data.getData()};
                } else if (data != null && data.getDataString() != null) {
                    results = new Uri[]{Uri.parse(data.getDataString())};
                } else if (cameraImageUri != null) {
                    results = new Uri[]{cameraImageUri};
                }
            }
            filePathCallback.onReceiveValue(results);
            filePathCallback = null;
        } else {
            super.onActivityResult(requestCode, resultCode, data);
        }
    }

    @Override
    public void onBackPressed() {
        if (webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
