package local.ediledger

import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

fun fresh() = UUID.randomUUID().toString().replace("-","")
fun JSONArray.items() = (0 until length()).map { getJSONObject(it) }

/** All changes are serialized by the storage executor. A sent operation is immutable:
 * if its response was lost, replay that exact operation before sending its successor. */
class Changes(val db:JSONObject) {
    val queue = db.getJSONArray("queue")
    private fun row(id:Long) = db.optJSONObject("snapshot")?.getJSONArray("entries")?.items()?.find { it.getLong("id")==id }
    private fun make(id:Long, base:String, data:JSONObject):JSONObject {
        val op=fresh()
        return JSONObject().put("op",op).put("edit",op).put("id",id).put("base",base).put("data",data)
    }
    fun save(cmd:JSONObject) {
        val id=cmd.getLong("id")
        val key=cmd.optString("key","")
        val index=queue.items().indexOfFirst { it.getString("op")==key }
        val item=queue.optJSONObject(index)
        val action=cmd.optString("action","save")
        if (key.isNotEmpty() && (item==null || item.getString("edit")!=cmd.getString("edit")))
            throw IllegalArgumentException("记录已同步或发生变化，请返回列表重新打开")
        if (item!=null && item.has("error")) {
            val current=row(item.getLong("id"))
            require((current?.optString("rev")?:"")==cmd.getString("seen")) {"电脑版本有变化，请重新比较"}
            if (action=="discard") {
                queue.remove(index)
                return
            }
            require(action=="resolve") {"请选择要保留的版本"}
            queue.put(index,make(current?.getLong("id")?:0,current?.getString("rev")?:"",cmd.getJSONObject("data")))
            return
        }
        require(action=="save") {"状态已变更"}
        val data=cmd.getJSONObject("data")
        if (item!=null) {
            if (item.optBoolean("sent")) item.put("next",data) else item.put("data",data)
            item.put("edit",fresh())
        } else {
            val base=cmd.getString("base")
            require(id==0L || (row(id)?.getString("rev")==base && queue.items().none {it.getLong("id")==id})) {
                "记录已变更，请重新打开后编辑"
            }
            queue.put(make(id,base,data))
        }
    }
    fun batch():JSONArray {
        val arr=JSONArray()
        for(item in queue.items()){
            if(item.has("error"))continue
            item.put("sent",true)
            val wire=JSONObject()
            for(k in listOf("op","id","base","data"))wire.put(k,item.get(k))
            arr.put(wire)
            if(arr.length()>=40)break
        }
        return arr
    }
    fun accept(reply:JSONObject,batch:JSONArray){
        val results=reply.getJSONArray("results").items()
        check(results.map{it.getString("op")}==batch.items().map{it.getString("op")})
        if(batch.length()>0 || !db.has("snapshot"))check(reply.has("snapshot"))
        if(reply.has("snapshot"))db.put("snapshot",reply.getJSONObject("snapshot"))
        for(result in results){
            val index=queue.items().indexOfFirst{it.getString("op")==result.getString("op")}
            val old=queue.getJSONObject(index)
            when {
                result.has("error")->old.put("error",result.getString("error")).put("edit",fresh())
                old.has("next")->queue.put(index,make(result.getLong("id"),result.getString("rev"),old.getJSONObject("next")))
                else->queue.remove(index)
            }
        }
        db.put("version",reply.getString("version")).put("last",System.currentTimeMillis())
    }
}
