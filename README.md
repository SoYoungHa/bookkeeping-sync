# 账簿 · Bookkeeping PC & Android 局域网同步套件

一套面向个人隐私的 **本地记账同步与移动端查账套件**：以 **PC 端按月/按年导入原始账单与对账为主**，通过 **家庭局域网 TLS 加密** 将本地 SQLite 账本同步至 Android「账簿」App，实现手机端 **离线随时查账、多维分析与隐私保护**。

> **上游项目致谢与来源说明**  
> 本项目的 PC 端记账引擎、账单导入（支付宝/微信/银行流水清洗与去重）以及本地 Web 看板能力，基于 GitHub 开源项目 **[bingchuH/Bookkeeping](https://github.com/bingchuH/Bookkeeping)**（AI Agent 本地 SQLite 个人记账 Skill）。  
> 为尊重原作者版权，**本仓库不包含 `bingchuH/Bookkeeping` 的源码**，仅提供与之配合使用的 **PC 局域网同步中心** 与 **Android「账簿」客户端**，运行时自动对接你本机已安装的 `bookkeeping` Skill。

---

## 核心设计理念

- **100% 本地离线，零云端中转**：账本数据库始终保留在你自己的电脑和手机上，不经过任何第三方服务器。
- **PC 导入为主，手机查账优先**：双端默认采用 **只读同步模式（电脑 → 手机）**，避免手机误操作改乱电脑对账后的账单；需要时也可随时在 PC 与 App 端一键开启双向同步与离线记账。
- **高安全局域网通信**：仅绑定私有家庭局域网网卡，采用自签名 TLS + 公钥 SHA-256 指纹钉扎（Certificate Pinning）+ 一次性扫码邀请 + 六位人工核对码授权；手机端使用 Android Keystore（AES-256-GCM）加密存储本地副本，且禁止截屏与后台预览（`FLAG_SECURE`）。

---

## 功能特性

### PC 端（桌面看板入口 + 局域网同步中心）

- **一键打开本地记账看板**（`启动记账看板.bat`）：对接本机 `bingchuH/Bookkeeping` Skill，仅监听 `127.0.0.1:18765`，关窗即停、不常驻后台。
- **美化版 HiDPI 桌面同步中心**（`sync/desktop.py`）：
  - 原生高分屏适配与 Windows 11 深翠标题栏融合，顶部展示账本笔数、账户数与覆盖周期（不展示敏感明细）。
  - 自动发现 Windows「专用（Private）」局域网网卡，网络切换或断开时自动停止服务。
  - **只读 / 双向模式开关**：默认「仅电脑单向同步到手机（只读）」，随时可切换允许手机写入。
  - **扫码 + 六位核对码配对**：生成限时二维码，两端核对数字一致后方可授权；支持随时一键撤销全部设备授权。
  - **同步前自动备份**：首次同步前自动生成并校验 SQLite 快照备份（`pragma quick_check`）。
- **同步服务与数据适配**（`sync/server.py`、`sync/ledger.py`）：
  - 仅暴露 `/v1/pair` 与 `/v1/sync` 两个 JSON 接口，拒绝跨域/非同子网请求。
  - 支持同步账目明细、账户余额、分类树以及 `account_debts`（应收应付）。
  - 双向模式下采用事务级乐观锁、操作幂等回执（`mobile_receipts_v1`）与自动重算余额，防止重复入账或覆盖冲突。
  - 可选安装电脑看板自动刷新补丁（`sync/install_dashboard.py`）。

### Android 端（「账簿」App）

- **纯粹的查账导航**：简洁 4 栏布局（**总览 · 账单 · 账户 · 同步**），无突兀悬浮记账按钮；点击账单先展示结构化 **只读详情抽屉**，支持一键「查同商户」「查同分类」。
- **多维总览与分析**：
  - 智能定位最近有账单的月份；支持 **月 / 年 / 全部** 切换，查看历史时段时独立提示「回到最新」。
  - 结余卡片展示 **环比变化**、**日均支出**、**结余率** 与收支笔数，点击收入/支出可直接下钻。
  - **可交互收支趋势图**：点击任意日/月/年柱条查看收支详情并跳转该时段明细。
  - **离线 SVG 环形图 + 分类占比**：支持 **支出 / 收入** 与 **大类 / 小类** 自由切换下钻。
  - **消费聚焦 Top 5**：一键切换「大额支出 Top 5」与「高频商户 Top 5」。
- **高效账单筛选**：实时搜索（商户/备注/分类/账户/金额）、快捷类型筛选、按日分组（含星期与当日收支小计）、按时间或金额升/降序排列。
- **账户与净资产**：汇总 **账面净资产 / 正资产 / 负余额（信用卡）** 与 **应收应付**，点击账户查看全时段流水。
- **隐私、外观与交互细节**：
  - 顶部栏 **一键隐藏金额（隐私模式）**，公共场合可将所有金额脱敏为 `****`。
  - 支持 **浅色 / 深色 / 跟随系统** 主题与 **红收绿支 / 绿收红支** 配色偏好，加密保存在本地。
  - 方向感页面切换动画、平滑底部抽屉与图表微交互，完整适配 Android 15 Edge-to-Edge 状态栏与手势条安全区。
- **可选手机记账**：在「同步 → 显示与偏好」中打开「启用手机记账与编辑」，即可使用离线记账、修改与冲突解决界面。

---

## 目录结构

```text
.
├── assets/
│   └── ledger.ico             # Windows 开始菜单与快捷方式图标
├── sync/
│   ├── desktop.py             # PC 端「账簿 · 电脑同步中心」图形界面
│   ├── server.py              # 局域网 HTTPS/TLS 同步服务端与设备配对管理
│   ├── ledger.py              # 对接 bookkeeping Skill 的事务与快照适配层
│   ├── install_dashboard.py   # 可选：为 PC 看板注入自动刷新与冲突提醒
│   └── qrcode-8.2.zip         # 离线二维码生成库
├── android/
│   ├── AndroidManifest.xml    # 应用清单（minSdk 26, targetSdk 35）
│   ├── src/                   # 原生 Kotlin（WebView、Keystore 加密、TLS 钉扎同步、扫码）
│   ├── assets/                # 离线前端（index.html / app.css / app.js）
│   ├── res/                   # 自适应矢量图标
│   ├── build.ps1              # 无需 Android Studio 的命令行编译与签名脚本
│   ├── toolchain.py           # 校验并下载固定版本 Kotlin/R8/Android SDK 工具链
│   └── tools.lock.json        # 工具链 SHA-256 锁定清单
├── tests/
│   ├── test_sync.py           # Python 同步协议、幂等、只读拦截与 HTTPS 单元测试
│   └── LedgerTest.kt          # Android 模拟器集成测试
├── 启动记账看板.bat            # Windows 一键启动本地 PC 看板
└── 启动安卓同步.bat            # Windows 一键启动 PC 同步中心
```

---

## 快速开始

### 1. 前置准备（PC 端）

1. 安装 Python 3.10+（需包含 `tkinter`、`Pillow`、`cryptography`）。
2. 安装并初始化上游项目 **[bingchuH/Bookkeeping](https://github.com/bingchuH/Bookkeeping)**，使其脚本位于以下任一路径（或通过环境变量 `BOOKKEEPING_SKILL_SCRIPTS` 指定）：
   - `~/.gemini/config/skills/bookkeeping/scripts/bookkeeping.py`
   - `~/.codex/skills/bookkeeping/scripts/bookkeeping.py`
3. 将本地 SQLite 账本路径设为环境变量 `BOOKKEEPING_DB_PATH`（默认读取项目根目录下的 `data/bookkeeping.db`）。

### 2. 安装 Android「账簿」App

- **直接安装**：从本仓库的 [Releases](../../releases) 页面下载最新签名版 `Bookkeeping-Android.apk` 安装到手机（支持 Android 8.0 及以上）。
- **自行本地编译**（需 JDK 17+ 与 Python 3）：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File android\build.ps1
  ```
  首次运行会按 `android/tools.lock.json` 自动校验下载编译工具链至 `.build-tools/`，并在本机 `%LOCALAPPDATA%\BookkeepingMobile\signing\` 生成独立签名密钥，最终输出已签名安装包 `dist\Bookkeeping-Android.apk`。

### 3. 局域网配对与同步

1. 确保电脑已连接家庭网络，且 Windows 网络配置文件设为 **「专用网络（Private）」**（同时确保 Windows 防火墙放行 `pythonw.exe` / `python.exe` 的专用网络入站）。
2. 双击运行 **`启动安卓同步.bat`**，选择家庭网卡并点击 **「开启同步」**。
3. 手机连接同一家庭 Wi-Fi，打开「账簿」App 扫描电脑二维码，核对两端六位数字一致后在电脑端点击批准即可完成同步。
4. 同步结束后直接关闭电脑同步窗口即可停止服务。

---

## 运行测试

```powershell
python -B -m unittest discover -s tests -v
```

测试完全使用临时目录中的隔离 SQLite 文件与本机回环 TLS 套接字，不会读取或改动真实账本数据。

---

## 隐私说明

本项目严禁将真实个人账单、SQLite 数据库、备份文件及签名密钥纳入版本控制，已在 `.gitignore` 中默认排除 `data/`、`bills/`、`dist/`、`*.db*`、`*.p12`、`*.key`、`*.pem` 等敏感路径与文件。
