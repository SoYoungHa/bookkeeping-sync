@file:Suppress("DEPRECATION")
package local.ediledger

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.hardware.Camera
import android.os.Bundle
import android.view.*
import android.widget.*
import com.google.zxing.BinaryBitmap
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

class Scanner:Activity(),SurfaceHolder.Callback {
    private var camera:Camera?=null
    private val reading=AtomicBoolean(false)
    private val worker=Executors.newSingleThreadExecutor()
    private lateinit var surface:SurfaceView
    private val reader=QRCodeReader()
    override fun onCreate(b:Bundle?){
        super.onCreate(b)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        surface=SurfaceView(this)
        surface.holder.addCallback(this)
        val frame=FrameLayout(this)
        frame.setBackgroundColor(Color.BLACK)
        frame.addView(surface,FrameLayout.LayoutParams(-1,-1,Gravity.CENTER))
        val hint=TextView(this).apply{
            text="扫描电脑「安卓同步」中的二维码\n请让配对码完整出现在画面中央"
            setTextColor(Color.WHITE);setBackgroundColor(0xb0000000.toInt())
            textSize=17f;gravity=Gravity.CENTER;setPadding(28,54,28,36)
        }
        frame.addView(hint,FrameLayout.LayoutParams(-1,-2,Gravity.TOP))
        val cancel=Button(this).apply{text="返回";setOnClickListener{finish()}}
        frame.addView(cancel,FrameLayout.LayoutParams(-2,-2,Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL).apply{bottomMargin=120})
        setContentView(frame)
    }
    override fun surfaceCreated(h:SurfaceHolder){start(h)}
    override fun surfaceDestroyed(h:SurfaceHolder){stop()}
    override fun surfaceChanged(h:SurfaceHolder,f:Int,w:Int,t:Int){}
    override fun onResume(){super.onResume();if(surface.holder.surface.isValid)start(surface.holder)}
    override fun onPause(){stop();super.onPause()}
    override fun onDestroy(){worker.shutdownNow();super.onDestroy()}
    private fun stop(){camera?.apply{setPreviewCallback(null);release()};camera=null}
    private fun start(holder:SurfaceHolder){
        if(camera!=null)return
        try{
            val id=(0 until Camera.getNumberOfCameras()).first{
                Camera.CameraInfo().apply{Camera.getCameraInfo(it,this)}.facing==Camera.CameraInfo.CAMERA_FACING_BACK
            }
            val cam=Camera.open(id)
            camera=cam
            val p=cam.parameters
            val size=p.supportedPreviewSizes.minBy{ kotlin.math.abs(it.width-1280)+kotlin.math.abs(it.height-720) }
            p.setPreviewSize(size.width,size.height)
            if(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE in p.supportedFocusModes)
                p.focusMode=Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE
            cam.parameters=p
            val angle=Camera.CameraInfo().apply{Camera.getCameraInfo(id,this)}.orientation
            val rotation=(angle+360-windowManager.defaultDisplay.rotation*90)%360
            cam.setDisplayOrientation(rotation)
            val ratio=if(rotation%180!=0)size.height.toDouble()/size.width else size.width.toDouble()/size.height
            val display=resources.displayMetrics
            val width=minOf(display.widthPixels,(display.heightPixels*ratio).toInt())
            surface.layoutParams=FrameLayout.LayoutParams(width,(width/ratio).toInt(),Gravity.CENTER)
            cam.setPreviewDisplay(holder)
            cam.setPreviewCallback { bytes,_ ->
                if(bytes!=null && reading.compareAndSet(false,true)){
                    val data=bytes.copyOf(size.width*size.height)
                    worker.execute{
                        try{
                            val source=PlanarYUVLuminanceSource(data,size.width,size.height,0,0,size.width,size.height,false)
                            val qr=reader.decode(BinaryBitmap(HybridBinarizer(source))).text
                            if(qr.startsWith("BK1|")){
                                runOnUiThread {setResult(RESULT_OK,Intent().putExtra("qr",qr));finish()}
                            }
                        } catch(_:Exception){} finally{reader.reset();reading.set(false)}
                    }
                }
            }
            cam.startPreview()
        }catch(_:Exception){
            stop()
            Toast.makeText(this,"无法打开后置相机，请检查权限和相机状态",Toast.LENGTH_LONG).show()
            finish()
        }
    }
}
