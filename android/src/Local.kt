package local.ediledger

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import org.json.JSONObject
import org.json.JSONArray
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import java.util.concurrent.Executors

object Local {
    val worker = Executors.newSingleThreadExecutor()
    private const val keyName = "ledger.key.1"
    private fun file(c: Context) = AtomicFile(File(c.noBackupFilesDir, "ledger.v1"))
    private fun key(create: Boolean): SecretKey {
        val keys = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val existing = keys.getKey(keyName, null)
        if (existing != null) return existing as SecretKey
        check(create) { "本机密钥不可用" }
        val kg = KeyGenerator.getInstance("AES", "AndroidKeyStore")
        kg.init(
            KeyGenParameterSpec.Builder(keyName, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build()
        )
        return kg.generateKey()
    }

    fun read(c: Context): JSONObject {
        val f = file(c)
        if (!f.baseFile.exists() && !File(f.baseFile.path + ".bak").exists())
            return JSONObject().put("queue", JSONArray())
        val bytes = f.readFully()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(false), GCMParameterSpec(128, bytes, 0, 12))
        return JSONObject(String(cipher.doFinal(bytes, 12, bytes.size - 12), Charsets.UTF_8))
    }

    fun write(c: Context, state: JSONObject) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key(true))
        check(cipher.iv.size == 12)
        val encrypted = cipher.doFinal(state.toString().toByteArray())
        val f = file(c)
        val stream = f.startWrite()
        try {
            stream.write(cipher.iv)
            stream.write(encrypted)
            f.finishWrite(stream)
        } catch (e: Exception) {
            f.failWrite(stream)
            throw e
        }
    }

    fun clear(c: Context) {
        require(read(c).getJSONArray("queue").length() == 0) { "还有未同步的记录，请先处理" }
        file(c).delete()
        KeyStore.getInstance("AndroidKeyStore").apply { load(null); deleteEntry(keyName) }
    }

    fun view(state: JSONObject): String = JSONObject().apply {
        for (k in listOf("queue", "snapshot", "last", "host", "version", "prefs", "readOnly")) {
            if (state.has(k)) put(k, state.get(k))
        }
    }.toString()
}
