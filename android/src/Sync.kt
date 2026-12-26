package local.ediledger

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import org.json.JSONObject
import java.net.URL
import java.net.Proxy
import java.net.InetAddress
import java.io.IOException
import java.util.Base64
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager
import javax.net.ssl.SSLException
import javax.net.ssl.SSLPeerUnverifiedException

class LinkIssue(val reason: String) : IOException(reason)

object Sync {
    private val b64 = Base64.getUrlEncoder().withoutPadding()
    private val rnd = SecureRandom()
    private val pass = Regex("[a-zA-Z0-9_-]{43}")
    private val invitation = Regex("[a-zA-Z0-9_-]{32}")
    private fun address(host: String): InetAddress {
        require(host.matches(Regex("""\d{1,3}(\.\d{1,3}){3}"""))) { "不是有效的局域网地址" }
        val parts = host.split(".").map { it.toInt() }
        require(parts.all { it in 0..255 }) { "地址无效" }
        val addr = InetAddress.getByAddress(parts.map { it.toByte() }.toByteArray())
        require(addr.isSiteLocalAddress && host == addr.hostAddress) { "仅支持私有局域网" }
        return addr
    }

    fun pairing(raw: String, old: JSONObject): JSONObject {
        val parts = raw.split("|")
        require(
            parts.size == 5 && parts[0] == "BK1" && parts[2] == "18766" &&
                pass.matches(parts[3]) && invitation.matches(parts[4])
        ) { "请扫描电脑「安卓同步」窗口内的二维码" }
        address(parts[1])
        require(!old.has("pin") || old.optString("pin") == parts[3]) { "电脑身份不同，无法合并到另一台电脑" }
        return JSONObject().put("host", parts[1]).put("pin", parts[3]).put("invite", parts[4])
            .put("code", (100000 + rnd.nextInt(900000)).toString())
            .put("token", b64.encodeToString(ByteArray(32).also { rnd.nextBytes(it) }))
    }

    private fun tls(pin: String): SSLContext {
        val trust = object : X509TrustManager {
            override fun getAcceptedIssuers() = emptyArray<X509Certificate>()
            override fun checkClientTrusted(chain: Array<X509Certificate>, auth: String) {
                throw CertificateException()
            }

            override fun checkServerTrusted(chain: Array<X509Certificate>, auth: String) {
                val leaf = chain.firstOrNull() ?: throw CertificateException()
                leaf.checkValidity()
                val actual = MessageDigest.getInstance("SHA-256").digest(leaf.publicKey.encoded)
                if (!MessageDigest.isEqual(actual, Base64.getUrlDecoder().decode(pin)))
                    throw CertificateException("身份不匹配")
            }
        }
        return SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }
    }

    private fun post(c: Context, conf: JSONObject, path: String, content: JSONObject): JSONObject {
        val host = conf.getString("host")
        val addr = address(host)
        val cm = c.getSystemService(ConnectivityManager::class.java)!!
        val wifi = cm.allNetworks.firstOrNull { n ->
            val caps = cm.getNetworkCapabilities(n)
            caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true &&
                caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN) &&
                cm.getLinkProperties(n)?.routes?.any {
                    it.gateway?.isAnyLocalAddress != false && it.destination.prefixLength > 0 && it.matches(addr)
                } == true
        } ?: throw LinkIssue("离线 · 等待连接电脑所在的 Wi-Fi")
        val conn = wifi.openConnection(URL("https://$host:18766/v1/$path"), Proxy.NO_PROXY) as HttpsURLConnection
        try {
            conn.sslSocketFactory = tls(conf.getString("pin")).socketFactory
            conn.instanceFollowRedirects = false
            conn.useCaches = false
            conn.connectTimeout = 3500
            conn.readTimeout = 12000
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.setRequestProperty("Authorization", "Bearer " + conf.getString("token"))
            conn.setRequestProperty("Content-Type", "application/json")
            conn.setRequestProperty("Connection", "close")
            val bytes = content.toString().toByteArray()
            conn.setFixedLengthStreamingMode(bytes.size)
            conn.outputStream.use { it.write(bytes) }
            when (conn.responseCode) {
                200, 202 -> return JSONObject(conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() })
                401 -> throw LinkIssue("授权失效 · 请重新扫码")
                403, 409 -> throw LinkIssue("配对未通过或已过期，请刷新电脑二维码")
                else -> throw LinkIssue("电脑返回错误 " + conn.responseCode + "，请检查同步窗口")
            }
        } catch (e: SSLPeerUnverifiedException) {
            throw LinkIssue("电脑证书不匹配，请检查配对")
        } catch (e: SSLException) {
            throw LinkIssue("安全连接失败，请核对电脑及两端时间")
        } finally {
            conn.disconnect()
        }
    }

    fun pairStep(c: Context, p: JSONObject): Boolean {
        val result = post(c, p, "pair", JSONObject().put("invite", p.getString("invite")).put("code", p.getString("code")))
        if (!result.optBoolean("paired")) return false
        val db = Local.read(c)
        require(!db.has("pin") || db.optString("pin") == p.getString("pin"))
        for (k in listOf("token", "pin", "host")) db.put(k, p.getString(k))
        Local.write(c, db)
        schedule(c)
        return true
    }

    fun run(c: Context, db: JSONObject): Boolean {
        if (!db.has("host")) return false
        val changes = Changes(db)
        var updated = false
        repeat(6) {
            val batch = changes.batch()
            // The persisted op ID survives a lost response and a process restart.
            if (batch.length() > 0) Local.write(c, db)
            val payload = JSONObject().put("ops", batch).put("version", db.optString("version", ""))
            val reply = post(c, db, "sync", payload)
            val oldRo = db.optBoolean("readOnly", false)
            val hasRo = reply.has("read_only")
            val newRo = if (hasRo) reply.optBoolean("read_only", false) else oldRo
            if (hasRo) db.put("readOnly", newRo)
            val dirty = reply.has("snapshot") || batch.length() > 0 || (hasRo && newRo != oldRo)
            val prior = db.optLong("last")
            changes.accept(reply, batch)
            if (dirty || System.currentTimeMillis() - prior >= 60000) Local.write(c, db)
            updated = updated || dirty
            if (changes.queue.items().none { !it.has("error") }) return updated
        }
        return updated
    }

    fun schedule(c: Context) {
        val js = c.getSystemService(JobScheduler::class.java)!!
        if (js.getPendingJob(81) == null) js.schedule(
            JobInfo.Builder(81, ComponentName(c, SyncJob::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_UNMETERED)
                .setPersisted(true).setPeriodic(15 * 60 * 1000L).build()
        )
    }
}

class SyncJob : JobService() {
    override fun onStartJob(p: JobParameters): Boolean {
        Local.worker.execute {
            try {
                Sync.run(this, Local.read(this))
            } catch (_: Exception) {
                /* Keep pending changes for the next job. */
            } finally {
                jobFinished(p, false)
            }
        }
        return true
    }

    override fun onStopJob(p: JobParameters) = false
}
