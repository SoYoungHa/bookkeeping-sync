param([switch]$CompileOnly, [switch]$ReuseDex)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$tools = Join-Path $root ".build-tools"
$bt = Join-Path $tools "android-15"
$api = Join-Path $tools "android-35\android.jar"
$kt = Join-Path $tools "kotlin"
$build = Join-Path $PSScriptRoot "build"
$dist = Join-Path $root "dist"
function Invoke-ToolChecked {
    $program, $arguments = $args
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "$program failed ($LASTEXITCODE)" }
}
New-Item -ItemType Directory -Force -Path $build,$dist | Out-Null
Push-Location $PSScriptRoot
try {
    Invoke-ToolChecked python -B toolchain.py
    if (!$ReuseDex) {
        $files = @(Get-ChildItem -Path "src\*.kt" | ForEach-Object {$_.FullName})
        Invoke-ToolChecked java -cp "$kt\*" org.jetbrains.kotlin.cli.jvm.K2JVMCompiler -jvm-target 1.8 -no-reflect -no-stdlib -classpath "$api;$kt\kotlin-stdlib.jar;$tools\zxing.jar" -d "$build\app.jar" @files
        Invoke-ToolChecked java -Xmx1500m -cp "$tools\r8.jar" com.android.tools.r8.D8 --release --lib "$api" --min-api 26 --output "$build" "$build\app.jar" "$kt\kotlin-stdlib.jar" "$kt\annotations.jar" "$tools\zxing.jar"
    }
    if ($CompileOnly) { return }
    Invoke-ToolChecked "$bt\aapt2.exe" compile --dir res -o "$build\resources.zip"
    Invoke-ToolChecked "$bt\aapt2.exe" link -o "$build\unsigned.apk" -I "$api" --manifest AndroidManifest.xml -A assets "$build\resources.zip"
    Invoke-ToolChecked python -B -c "import zipfile; z=zipfile.ZipFile('build/unsigned.apk','a'); z.write('build/classes.dex','classes.dex'); z.close()"
    Invoke-ToolChecked "$bt\zipalign.exe" -f 4 "$build\unsigned.apk" "$build\aligned.apk"
    $keys=Join-Path $env:LOCALAPPDATA "BookkeepingMobile\signing"
    New-Item -ItemType Directory -Force -Path $keys | Out-Null
    $store=Join-Path $keys "ledger.p12"
    $protected=Join-Path $keys "password.dpapi"
    if(!(Test-Path -LiteralPath $store)){
        if(Test-Path -LiteralPath $protected){throw "Signing key missing. Restore the original key before building."}
        $env:BK_SIGN_PASS= (python -B -c "import secrets;print(secrets.token_hex(32))")
        Invoke-ToolChecked keytool -genkeypair -keystore $store -alias ledger -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=Bookkeeping Personal Android" -storetype PKCS12 "-storepass:env" BK_SIGN_PASS "-keypass:env" BK_SIGN_PASS
        ConvertTo-SecureString -AsPlainText -Force $env:BK_SIGN_PASS | ConvertFrom-SecureString | Set-Content -LiteralPath $protected -Encoding ascii
    } else {
        $sec=Get-Content -LiteralPath $protected | ConvertTo-SecureString
        $env:BK_SIGN_PASS=([System.Net.NetworkCredential]::new("",$sec)).Password
    }
    $apk=Join-Path $dist 'Bookkeeping-Android.apk'
    Invoke-ToolChecked java -jar "$bt\lib\apksigner.jar" sign --ks $store --ks-key-alias ledger --ks-pass env:BK_SIGN_PASS --v4-signing-enabled false --out $apk "$build\aligned.apk"
    Invoke-ToolChecked java -jar "$bt\lib\apksigner.jar" verify --verbose $apk
    Get-FileHash $apk | Format-List
} finally {
    $env:BK_SIGN_PASS=$null
    Pop-Location
}
