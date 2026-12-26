package local.ediledger.tests

import android.app.Activity
import android.app.Instrumentation
import android.content.Intent
import android.os.Bundle
import android.os.Build
import android.view.ViewGroup
import android.webkit.WebView
import android.graphics.BitmapFactory
import com.google.zxing.*
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Disposable Android emulator and fixture account only. */
class LedgerTest : Instrumentation() {
    private lateinit var view:WebView
    private lateinit var opts:Bundle
    override fun onCreate(args:Bundle?) { opts=args?:Bundle(); start() }
    private fun js(q:String):String {
        val latch=CountDownLatch(1)
        var response=""
        runOnMainSync{view.evaluateJavascript(q){response=it?:"";latch.countDown()}}
        check(latch.await(10,TimeUnit.SECONDS))
        return response
    }
    private fun until(q:String,n:Int=50){
        repeat(n){
            if(js("!!($q)")=="true")return
            Thread.sleep(300)
        }
        error("Not satisfied: $q. Status "+js("document.body.innerText.slice(0,160)"))
    }
    private fun click(id:String){js("document.querySelector('[data-do=\"$id\"]').click()")}
    override fun onStart(){
        val result=Bundle()
        try{
            check(Build.HARDWARE=="ranchu" || Build.HARDWARE=="goldfish")
            val activity=startActivitySync(Intent().setClassName("local.ediledger","local.ediledger.MainActivity").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            runOnMainSync{view=activity.findViewById<ViewGroup>(android.R.id.content).getChildAt(0) as WebView}
            until("window.phoneEvent && window.Book")
            val mode=opts.getString("mode","camera")
            if(mode=="camera"){
                until("document.querySelector('[data-do=scan]')")
                click("scan")
                until("document.querySelector('.hero .big')",85)
            } else if(mode=="fixture"){
                val bmp=context.assets.open("qr.png").use{BitmapFactory.decodeStream(it)}
                val pixels=IntArray(bmp.width*bmp.height)
                bmp.getPixels(pixels,0,bmp.width,0,0,bmp.width,bmp.height)
                val qr=QRCodeReader().decode(BinaryBitmap(HybridBinarizer(RGBLuminanceSource(bmp.width,bmp.height,pixels)))).text
                check(qr.startsWith("BK1|10.0.2.2|18766|"))
                runOnMainSync {
                    val m=activity.javaClass.getDeclaredMethod("onActivityResult",Int::class.javaPrimitiveType,Int::class.javaPrimitiveType,Intent::class.java)
                    m.isAccessible=true
                    m.invoke(activity,43,Activity.RESULT_OK,Intent().putExtra("qr",qr))
                }
            }
            until("snapshot && snapshot.accounts.includes('银行卡')")
            check(js("state.host")=="\"10.0.2.2\"")
            check(js("rows.length").toInt()>=28)
            click("rows")
            js("document.getElementById('query').value='早餐';document.getElementById('query').dispatchEvent(new Event('input'))")
            until("document.querySelectorAll('.bookrow').length>0 && [...document.querySelectorAll('.bookrow')].every(r=>r.innerText.includes('早餐'))")
            if(mode=="offline"){
                click("new")
                js("document.getElementById('amount').value='42.61'; document.getElementById('merchant').value='Offline QA'; document.getElementById('category').value='餐饮/饮料';document.getElementById('submit').click()")
                until("!editor && state.queue.length===1")
                js("edit(rows.find(r=>r.transaction_object==='Offline QA'));document.getElementById('amount').value='42.79';document.getElementById('submit').click()")
                until("!editor && rows.some(r=>r.transaction_object==='Offline QA' && r.amount_cents===4279)")
            }else if(mode=="resume"){
                until("state.queue.length===0 && rows.some(r=>r.transaction_object==='Offline QA' && r.amount_cents===4279 && r.id>0)")
                js("edit(rows.find(r=>r.transaction_object==='Offline QA'));document.getElementById('note').value='edit ok';document.getElementById('submit').click()")
                until("!editor && !state.queue.length && rows.some(r=>r.note==='edit ok')")
            }else if(mode=="pull"){
                until("!state.queue.length && rows.some(r=>r.note==='from desktop')")
                click("accounts")
                until("document.body.innerText.includes('银行卡')")
            }
            result.putString("stream","PASS "+mode+" · "+js("rows.length")+" entries, queue "+js("state.queue.length"))
            finish(Activity.RESULT_OK,result)
        }catch(e:Throwable){
            result.putString("stream","FAIL "+e.stackTraceToString().take(650))
            finish(Activity.RESULT_CANCELED,result)
        }
    }
}
