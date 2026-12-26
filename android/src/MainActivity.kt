package local.ediledger

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.job.JobScheduler
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import com.google.zxing.BinaryBitmap
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.webkit.*
import android.widget.FrameLayout
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean

class MainActivity : Activity() {
    private lateinit var web: WebView
    private val handler = Handler(Looper.getMainLooper())
    private val busy = AtomicBoolean(false)
    @Volatile private var pairing: JSONObject? = null
    @Volatile private var active = false
    private var ready = false
    private val scriptOrigin = "https://ledger.invalid/"

    private fun emit(event: String, payload: String = "") {
        val escaped = JSONObject.quote(payload).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        handler.post {
            if (!isDestroyed && !isFinishing) {
                web.evaluateJavascript("window.phoneEvent && phoneEvent('$event',$escaped);", null)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun applyBars(dark: Boolean) {
        val bg = if (dark) Color.rgb(17, 23, 21) else Color.rgb(247, 246, 240)
        val nav = if (dark) Color.rgb(24, 33, 30) else Color.rgb(255, 254, 250)
        window.statusBarColor = bg
        window.navigationBarColor = nav
        window.decorView.setBackgroundColor(bg)
        findViewById<ViewGroup?>(android.R.id.content)?.setBackgroundColor(bg)
        if (::web.isInitialized) web.setBackgroundColor(bg)
        if (Build.VERSION.SDK_INT >= 30) {
            val ctrl = window.insetsController
            val mask = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
            ctrl?.setSystemBarsAppearance(if (dark) 0 else mask, mask)
        } else {
            val light = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
            window.decorView.systemUiVisibility = if (dark) 0 else light
        }
    }

    private fun loadLocal() {
        Local.worker.execute {
            try {
                val state = Local.read(this)
                emit("state", Local.view(state))
                if (state.has("host")) Sync.schedule(this)
            } catch (_: Exception) {
                emit("problem", "本地账本读取失败。请保留应用数据，检查设备密钥或存储。")
            }
        }
    }

    private fun sync() {
        if (!ready || pairing != null || !busy.compareAndSet(false, true)) return
        Local.worker.execute {
            try {
                val db = Local.read(this)
                if (db.has("host")) {
                    if (Sync.run(this, db)) emit("state", Local.view(db))
                    emit("online", db.optLong("last").toString())
                }
            } catch (e: LinkIssue) {
                emit("status", e.reason)
            } catch (_: IOException) {
                emit("status", "离线 · 检查电脑同步窗口和网络")
            } catch (_: Exception) {
                emit("status", "同步未完成，请检查电脑与手机存储")
            } finally {
                busy.set(false)
            }
        }
    }

    private val tick = object : Runnable {
        override fun run() {
            if (!active) return
            sync()
            handler.postDelayed(this, 20000)
        }
    }

    private fun checkPair(p: JSONObject, remaining: Int) {
        if (pairing !== p) return
        Local.worker.execute {
            try {
                if (pairing !== p) return@execute
                if (remaining <= 0) throw LinkIssue("配对已超时，请重新扫码")
                if (Sync.pairStep(this, p)) {
                    pairing = null
                    emit("code")
                    handler.post { loadLocal(); sync() }
                } else {
                    handler.postDelayed({ checkPair(p, remaining - 1) }, 1500L)
                }
            } catch (e: Exception) {
                pairing = null
                emit("code")
                emit("problem", if (e is LinkIssue) e.reason else "配对失败。请检查同一 Wi-Fi、电脑同步窗口及防火墙。")
            }
        }
    }

    private fun scan() {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(arrayOf(Manifest.permission.CAMERA), 42)
        else startActivityForResult(Intent(this, Scanner::class.java), 43)
    }

    override fun onRequestPermissionsResult(code: Int, p: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, p, results)
        if (code == 42 && results.firstOrNull() == PackageManager.PERMISSION_GRANTED) scan()
        else emit("problem", "需要相机权限扫描电脑配对码。")
    }

    override fun onActivityResult(request: Int, result: Int, intent: Intent?) {
        super.onActivityResult(request, result, intent)
        if (result != RESULT_OK || intent == null) return
        if (request == 44) {
            val uri = intent.data ?: return
            if (uri.scheme != "content") return
            Local.worker.execute {
                try {
                    beginPair(decodeImage(uri))
                } catch (_: Exception) {
                    emit("problem", "未识别配对码，请选择清晰的二维码照片")
                }
            }
            return
        }
        if (request == 43) beginPair(intent.getStringExtra("qr") ?: return)
    }

    private fun decodeImage(uri: Uri): String {
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        contentResolver.openInputStream(uri).use { BitmapFactory.decodeStream(it, null, options) }
        require(options.outWidth > 0 && options.outHeight > 0)
        while (maxOf(options.outWidth, options.outHeight) / options.inSampleSize.coerceAtLeast(1) > 1800)
            options.inSampleSize = options.inSampleSize.coerceAtLeast(1) * 2
        options.inJustDecodeBounds = false
        val bmp = contentResolver.openInputStream(uri).use { BitmapFactory.decodeStream(it, null, options) }!!
        val pixels = IntArray(bmp.width * bmp.height)
        bmp.getPixels(pixels, 0, bmp.width, 0, 0, bmp.width, bmp.height)
        val image = RGBLuminanceSource(bmp.width, bmp.height, pixels)
        bmp.recycle()
        return QRCodeReader().decode(BinaryBitmap(HybridBinarizer(image))).text
    }

    private fun beginPair(raw: String) {
        Local.worker.execute {
            try {
                val p = Sync.pairing(raw, Local.read(this))
                pairing = p
                emit("code", p.getString("code"))
                checkPair(p, 110)
            } catch (e: IllegalArgumentException) {
                emit("problem", e.message ?: "配对码无效")
            } catch (_: Exception) {
                emit("problem", "配对失败，请检查本地存储")
            }
        }
    }

    private inner class Bridge {
        @JavascriptInterface
        fun scanCode() {
            handler.post { if (pairing == null) scan() }
        }

        @JavascriptInterface
        fun pickCode() {
            handler.post {
                val pick = Intent(Intent.ACTION_OPEN_DOCUMENT).setType("image/*")
                    .addCategory(Intent.CATEGORY_OPENABLE).putExtra(Intent.EXTRA_LOCAL_ONLY, true)
                try {
                    startActivityForResult(pick, 44)
                } catch (_: Exception) {
                    emit("problem", "请直接用相机扫码")
                }
            }
        }

        @JavascriptInterface
        fun refresh() {
            handler.post { loadLocal(); sync() }
        }

        @JavascriptInterface
        fun cancelPair() {
            pairing = null
            emit("code")
        }

        @JavascriptInterface
        fun setTheme(dark: Boolean) {
            handler.post { applyBars(dark) }
        }

        @JavascriptInterface
        fun setPrefs(raw: String) {
            Local.worker.execute {
                try {
                    val incoming = JSONObject(raw)
                    val clean = JSONObject()
                    val theme = incoming.optString("theme", "auto")
                    clean.put("theme", if (theme in listOf("auto", "light", "dark")) theme else "auto")
                    clean.put("hideAmounts", incoming.optBoolean("hideAmounts", false))
                    clean.put("invertColors", incoming.optBoolean("invertColors", false))
                    clean.put("editMode", incoming.optBoolean("editMode", false))
                    val db = Local.read(this@MainActivity)
                    db.put("prefs", clean)
                    Local.write(this@MainActivity, db)
                } catch (_: Exception) {
                    // Ignore invalid preference payloads
                }
            }
        }

        @JavascriptInterface
        fun save(raw: String) {
            Local.worker.execute {
                try {
                    val db = Local.read(this@MainActivity)
                    check(db.has("snapshot"))
                    Changes(db).save(JSONObject(raw))
                    Local.write(this@MainActivity, db)
                    emit("saved", Local.view(db))
                    handler.post { sync() }
                } catch (e: IllegalArgumentException) {
                    emit("problem", e.message ?: "无法保存")
                } catch (_: Exception) {
                    emit("problem", "未保存，请检查存储空间和账本状态")
                }
            }
        }

        @JavascriptInterface
        fun wipe() {
            handler.post {
                AlertDialog.Builder(this@MainActivity).setTitle("清除手机上的账本？")
                    .setMessage("仅移除本机副本及配对信息，不影响电脑账本。请在电脑端撤销旧设备授权。")
                    .setNegativeButton("取消", null).setPositiveButton("清除本机") { _, _ ->
                        pairing = null
                        Local.worker.execute {
                            try {
                                Local.clear(this@MainActivity)
                                getSystemService(JobScheduler::class.java)?.cancel(81)
                                handler.post { recreate() }
                            } catch (_: Exception) {
                                emit("problem", "无法清除，请检查是否还有未同步的记录")
                            }
                        }
                    }.show()
            }
        }
    }

    @Suppress("DEPRECATION")
    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        web = WebView(this)
        with(web.settings) {
            javaScriptEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            domStorageEnabled = false
            cacheMode = WebSettings.LOAD_NO_CACHE
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            setSupportMultipleWindows(false)
        }
        web.addJavascriptInterface(Bridge(), "Book")
        web.webChromeClient = WebChromeClient()
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, req: WebResourceRequest) = true
            override fun shouldInterceptRequest(view: WebView, req: WebResourceRequest): WebResourceResponse {
                val u = req.url.toString()
                val name = u.removePrefix(scriptOrigin)
                val type = when (name) {
                    "index.html" -> "text/html"
                    "app.js" -> "application/javascript"
                    "app.css" -> "text/css"
                    else -> null
                }
                return if (u.startsWith(scriptOrigin) && type != null)
                    WebResourceResponse(type, "utf-8", assets.open(name))
                else WebResourceResponse("text/plain", "utf-8", 403, "Blocked", emptyMap(), ByteArrayInputStream(byteArrayOf()))
            }

            override fun onPageFinished(view: WebView, url: String) {
                if (url == scriptOrigin + "index.html") {
                    ready = true
                    loadLocal()
                    sync()
                }
            }
        }
        setContentView(
            web,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )
        applyBars(false)
        // Apply insets to the content FrameLayout rather than WebView directly,
        // because WebView ignores its own padding under Android 15+ edge-to-edge.
        val content = findViewById<ViewGroup>(android.R.id.content)
        content.setOnApplyWindowInsetsListener { v, ins ->
            if (Build.VERSION.SDK_INT >= 30) {
                val bars = ins.getInsets(
                    WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime()
                )
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                WindowInsets.CONSUMED
            } else {
                v.setPadding(
                    ins.systemWindowInsetLeft,
                    ins.systemWindowInsetTop,
                    ins.systemWindowInsetRight,
                    ins.systemWindowInsetBottom
                )
                ins.consumeSystemWindowInsets()
            }
        }
        content.requestApplyInsets()
        web.loadUrl(scriptOrigin + "index.html")
    }

    override fun onResume() {
        super.onResume()
        active = true
        if (ready) loadLocal()
        handler.post(tick)
    }

    override fun onPause() {
        active = false
        handler.removeCallbacks(tick)
        super.onPause()
    }

    @Deprecated("Webview navigation")
    override fun onBackPressed() {
        web.evaluateJavascript("window.goBack && goBack()") { if (it != "true") moveTaskToBack(true) }
    }

    override fun onDestroy() {
        pairing = null
        ready = false
        handler.removeCallbacksAndMessages(null)
        web.removeJavascriptInterface("Book")
        web.destroy()
        super.onDestroy()
    }
}
