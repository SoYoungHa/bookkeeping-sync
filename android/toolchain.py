"""Rebuild the pinned Android/Kotlin command-line toolchain in this workspace."""
import hashlib, json, zipfile, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent / '.build-tools'
MAVEN = 'https://repo.maven.apache.org/maven2/'
GOOGLE = 'https://dl.google.com/android/repository/'
jars = [
 ('org.jetbrains.kotlin','kotlin-compiler-embeddable','2.1.21'),
 ('org.jetbrains.kotlin','kotlin-stdlib','2.1.21'),
 ('org.jetbrains.kotlin','kotlin-script-runtime','2.1.21'),
 ('org.jetbrains.kotlin','kotlin-reflect','1.6.10'),
 ('org.jetbrains.kotlin','kotlin-daemon-embeddable','2.1.21'),
 ('org.jetbrains.intellij.deps','trove4j','1.0.20200330'),
 ('org.jetbrains.kotlinx','kotlinx-coroutines-core-jvm','1.8.0'),
 ('org.jetbrains','annotations','13.0'),
 ('org.json','json','20240303'),
 ('com.google.zxing','core','3.5.3')
]
files = {('zxing.jar' if a=='core' else 'kotlin/'+a+'.jar'):
         MAVEN+g.replace('.','/')+f'/{a}/{v}/{a}-{v}.jar' for g,a,v in jars}
files["r8.jar"]="https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.9.35/r8-8.9.35.jar"
for name in ('platform-35_r02.zip','build-tools_r35_windows.zip'):
    files[name]=GOOGLE+name

def fetch(item):
    name,url=item
    path=ROOT/name
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():
        with urllib.request.urlopen(url,timeout=150) as r:
            data=r.read()
        if hashlib.sha256(data).hexdigest()!=lock[name]:
            raise RuntimeError('Checksum mismatch for '+name)
        path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest()!=lock[name]:
        raise RuntimeError('Checksum mismatch for '+name)

if __name__=='__main__':
    lock=json.loads((BASE/'tools.lock.json').read_text('utf8'))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch,files.items()))
    for name,target in [('platform-35_r02.zip','android-35/android.jar'),('build-tools_r35_windows.zip','android-15/aapt2.exe')]:
        if not (ROOT/target).exists():
            with zipfile.ZipFile(ROOT/name) as z:z.extractall(ROOT)
