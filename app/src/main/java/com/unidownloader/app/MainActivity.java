package com.unidownloader.app;

import android.Manifest;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.webkit.DownloadListener;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.URLUtil;
import android.widget.Toast;

import java.net.HttpURLConnection;
import java.net.URL;

public class MainActivity extends Activity {

    private static final String LOCAL_URL = "http://127.0.0.1:8765/";
    private WebView webView;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        if (Build.VERSION.SDK_INT >= 33 &&
                checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                        != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(
                    new String[]{Manifest.permission.POST_NOTIFICATIONS}, 44);
        }

        Intent service = new Intent(this, ServerService.class);

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(service);
        } else {
            startService(service);
        }

        webView = new WebView(this);
        setContentView(webView);

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setLoadsImagesAutomatically(true);

        webView.setWebViewClient(new WebViewClient());
        webView.setWebChromeClient(new WebChromeClient());

        webView.setDownloadListener(
                (url, userAgent, contentDisposition, mimeType, contentLength) -> {
                    try {
                        String filename = URLUtil.guessFileName(
                                url, contentDisposition, mimeType);

                        DownloadManager.Request request =
                                new DownloadManager.Request(Uri.parse(url));

                        request.setTitle(filename);
                        request.setDescription("Saving from UniDownloader");

                        request.setNotificationVisibility(
                                DownloadManager.Request
                                        .VISIBILITY_VISIBLE_NOTIFY_COMPLETED);

                        request.setDestinationInExternalPublicDir(
                                Environment.DIRECTORY_DOWNLOADS, filename);

                        request.setAllowedOverMetered(true);
                        request.setAllowedOverRoaming(true);

                        if (userAgent != null) {
                            request.addRequestHeader("User-Agent", userAgent);
                        }

                        DownloadManager manager =
                                (DownloadManager) getSystemService(
                                        Context.DOWNLOAD_SERVICE);

                        manager.enqueue(request);

                        Toast.makeText(this,
                                "Download started — check Downloads",
                                Toast.LENGTH_LONG).show();

                    } catch (Exception e) {
                        Toast.makeText(this,
                                "Could not save file: " + e.getMessage(),
                                Toast.LENGTH_LONG).show();
                    }
                });

        waitForBackendThenLoad();
    }

    private void waitForBackendThenLoad() {

        new Thread(() -> {

            boolean ready = false;

            for (int i = 0; i < 60; i++) {
                try {
                    HttpURLConnection c = (HttpURLConnection)
                            new URL("http://127.0.0.1:8765/")
                                    .openConnection();

                    c.setConnectTimeout(500);
                    c.setReadTimeout(500);
                    c.connect();

                    ready = c.getResponseCode() == 200;
                    c.disconnect();

                    if (ready) break;

                } catch (Exception ignored) {
                    try {
                        Thread.sleep(500);
                    } catch (InterruptedException ignored2) {
                        Thread.currentThread().interrupt();
                        break;
                    }
                }
            }

            final boolean serverReady = ready;

            runOnUiThread(() -> {

                if (serverReady) {
                    webView.loadUrl(LOCAL_URL);
                } else {
                    Toast.makeText(this,
                            "UniDownloader engine did not start. Please reopen the app.",
                            Toast.LENGTH_LONG).show();
                }
            });

        }).start();
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
