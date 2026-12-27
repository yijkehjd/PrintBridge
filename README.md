# PrintBridge · 手机远程打印

[![CI & Release](https://github.com/yijkehjd/PrintBridge/actions/workflows/ci-release.yml/badge.svg)](https://github.com/yijkehjd/PrintBridge/actions/workflows/ci-release.yml)
[![Latest Release](https://img.shields.io/github/v/release/yijkehjd/PrintBridge?display_name=tag)](https://github.com/yijkehjd/PrintBridge/releases/latest)

把手机变成电脑的“无线打印入口”：手机选文件 → 点打印 → 同一局域网内的 Windows 电脑调用系统打印接口 → 传统 USB 打印机出纸。
**全程局域网直连**：不经过外网、不需要云服务器、不注册账号、不依赖任何收费 SDK。

```
手机 App（打印助手） ──(局域网 HTTP :8765)──▶ 电脑端 PrintBridge（Windows） ──(系统已装驱动)──▶ 打印机
                          ▲
                          └──(UDP 45679 广播发现，自动列出局域网内的电脑)
```

## 直接下载成品（无需本地编译）

打开 **[Releases](https://github.com/yijkehjd/PrintBridge/releases/latest)**，下载：

| 文件 | 说明 |
| --- | --- |
| `PrintBridge-PC.zip` | Windows 10/11 64 位电脑端。解压后双击 `PrintBridge.exe` 即可运行（PyInstaller 单文件，**无需安装 Python**） |
| `PrintBridge.apk` | Android 7.0+ 手机端“打印助手”（包名 `com.printbridge.app`，已签名，可直接安装） |
| `USAGE.md` | 详细使用说明与常见问题 |
| `SHA256SUMS.txt` | 两个安装包的 SHA256 校验值 |

> **无需任何 Secrets 也能跑通出包**：`ANDROID_KEYSTORE_BASE64 / KEYSTORE_PASSWORD / KEY_ALIAS / KEY_PASSWORD` 全部未配置时，CI 会自动生成临时 keystore 完成签名并保证 APK 可安装，Release 说明中会注明本次是“正式签名”还是“临时签名”。配置了 Secrets 则优先使用正式证书。

电脑端源码目录里还保留 `pc/启动.bat`：如果这台 Windows 上恰好有 Python 3.9+，也可以在源码目录双击它直接以源码方式启动（备用方案，非必需）。

## 功能一览

### 电脑端（Windows，`pc/`）

- 双击运行：单文件 `PrintBridge.exe`（`--onefile --windowed`），另有源码备用 `启动.bat`。
- GUI 常驻显示：服务状态、本机局域网 IP、HTTP 端口、6 位配对码（+ 配对二维码）、系统默认打印机、已装打印机列表（名称/是否默认/状态）、最近打印任务（文件名/打印机/份数/时间/结果）。
- 按钮：复制地址、复制配对码、重新生成配对码（旧 token 全部失效）、刷新打印机、打开测试网页、查看日志、退出程序；勾选“开机自启”。
- 关闭窗口最小化到**系统托盘**继续运行；托盘菜单：显示主窗口 / 打开测试网页 / 退出。
- 打印完全走 **Windows 已装驱动与文件关联**，不按型号适配：
  - 默认打印机：Shell `print` 动词；
  - 指定非默认打印机：优先 `printto` 动词；失败则临时切换默认打印机 → `print` → 无论如何恢复原默认打印机，并在结果消息里说明用了哪种方式、是否已恢复；
  - 份数/纸张/双面沿用打印机默认设置（份数 1~9 通过提交多次实现）。
- 支持类型：PDF、JPG/JPEG/PNG/BMP/WEBP、DOC/DOCX、XLS/XLSX、TXT。类型不支持返回 415；系统没有能打印该类型的程序时（如没装 Word/WPS）回传明确中文原因，例如“未检测到可打印 .docx 的程序，请安装 Word/WPS 或另存为 PDF（系统错误 1155：…）”。
- 结果真实：系统接受 → `已提交打印队列`；失败 → 回传 Windows 系统错误原文。
- 首次启动自动尝试添加入站防火墙规则（TCP HTTP 端口 + UDP 45679），失败（通常是未提权）时窗口底部提示并在界面给出手动步骤。
- 健壮性：单实例运行（命名互斥体）；端口被占用时给出可操作的中文提示（改 `data/config.json` 的 `port`）；上传文件名清洗（防路径穿越、保留中文/空格/括号）；流式写盘；100MB 上限；`data/` 目录（`config.json`、`jobs.json`、`spool/` 自动保留最近 N 份、`logs/` 滚动日志 1MB×5）。

### 手机端（Android，`android/`，原生 Java + Gradle）

- 应用名“打印助手”，包名 `com.printbridge.app`，minSdk 24 / targetSdk 34；**仅**申请 `INTERNET`、`ACCESS_NETWORK_STATE`、`ACCESS_WIFI_STATE` 三个权限；允许局域网明文 HTTP；无第三方在线 SDK。
- 单页中文界面完成全部操作：
  1. **连接**：打开即向 UDP 45679 广播发现电脑（名称+IP+端口，点选即连）；也可手动输入 `IP:端口`；配对时还可点“扫码”用系统相机拍电脑端窗口的配对二维码，一次完成地址 + 配对码。
  2. **配对**：首次输入电脑上的 6 位配对码；`token + 地址 + 配对码` 存 SharedPreferences，重启免配对；遇到 401 自动用保存的配对码重配，失败才提示重输。
  3. **选文件**：SAF 系统选择器（`ACTION_OPEN_DOCUMENT`），支持多选，显示文件名与大小。
  4. **打印设置**：打印机下拉框（来自电脑，默认选中默认打印机，可刷新）、份数 1~9。
  5. **发起打印**：逐个上传，显示进度条/百分比（可取消）；逐条展示成功/失败及电脑端返回的中文原因；展示最近打印记录（`/api/jobs`）。
- 中文错误提示齐全：未发现电脑（提示检查同一 WiFi / 电脑端是否启动 / 防火墙）、连接失败、连接超时、配对码错、无默认打印机、打印机不存在、文件过大、类型不支持、系统错误原文；网络操作全部在后台线程，不阻塞 UI、不 ANR。

## HTTP 接口（电脑端，默认 `http://电脑IP:8765`）

错误体统一：`{"ok": false, "error": "中文说明"}`。

| 接口 | 鉴权 / 请求 | 成功返回 |
| --- | --- | --- |
| `GET /api/ping` | 无 | `ok`、`service`、`version`、`name`、`pair_required`、`http_port` |
| `POST /api/pair` | JSON `{"code":"6位配对码","device":"手机型号"}` | `ok`、`token`（32 字节随机 hex）；配对码错 `403` |
| `GET /api/printers` | 请求头 `X-Token`；可加 `?fresh=1` 跳过几秒缓存重新枚举（手机端上传前校验目标打印机用） | `ok`、`default_printer`、`printers:[{name, default, status}]` |
| `POST /api/print` | `X-Token`；`X-File-Name`（URL 编码）、`X-Printer`（URL 编码，可空=默认打印机）、`X-Copies`（1~9）；请求体=文件原始字节 | `ok`、`taskId`、`filename`、`printer`、`copies`、`message` |
| `GET /api/jobs` | 请求头 `X-Token` | `ok`、`jobs`（最近 20 条，最新在前）、`count` |
| `GET /` | 无 | 内置中文网页测试页（不依赖外网资源） |

错误码：`401` token 无效；`403` 配对码错；`404` 打印机不存在/无默认打印机；`413` 超过 100MB；`415` 类型不支持；`400` 参数错误（份数非 1~9、文件名缺失等）；`411` 缺少 Content-Length；`500` 打印/IO 失败（`error` 为系统错误原文或中文原因）。
另：UDP `45679` 收到以 `PRINTBRIDGE_DISCOVER` 开头的探测包后，回复 JSON（服务名、版本、主机名、`http_port`、`udp_port`，**不含配对码**）。

## 仓库结构

```
PrintBridge/
├─ .github/workflows/ci-release.yml   # 云端：测试 → 打包 → 签名 → 校验 → 发布 Release
├─ pc/                                # 电脑端（Windows）
│  ├─ main.py                         #   GUI 入口（Tkinter + 托盘 + 单实例 + 防火墙 + 二维码）
│  ├─ printbridge/
│  │  ├─ config.py                    #   data/ 存储：配对码、token(hash)、任务、spool 清理
│  │  ├─ printers.py                  #   打印机枚举 + Shell print/printto + 临时切换默认打印机回退
│  │  ├─ server.py                    #   HTTP API + UDP 发现 + 无界面模式
│  │  ├─ web.py                       #   内置网页测试页
│  │  ├─ winutil.py                   #   单实例互斥体、防火墙规则、开机自启
│  │  └─ utils.py                     #   文件名清洗、LAN IP、滚动日志
│  ├─ make_icon.py                    #   用代码绘制 assets/printbridge.ico（打包前运行）
│  ├─ requirements.txt                #   pystray / Pillow / qrcode / pyinstaller
│  ├─ PrintBridge.spec                #   PyInstaller 打包配置（单文件、无控制台）
│  └─ 启动.bat                        #   源码方式启动（备用）
├─ android/                           # 手机端（Gradle 工程，可独立用 Android Studio 打开）
│  ├─ settings.gradle / build.gradle / gradle.properties
│  └─ app/
│     ├─ build.gradle                 #   AGP 8.5.2，签名由 -P / ORG_GRADLE_PROJECT_* 注入
│     └─ src/main/
│        ├─ AndroidManifest.xml
│        ├─ java/com/printbridge/app/
│        │  ├─ MainActivity.java      #   单页 UI + 全部交互流程
│        │  ├─ ApiClient.java         #   HttpURLConnection 客户端（流式上传/进度/取消）
│        │  ├─ Discovery.java         #   UDP 广播发现
│        │  ├─ QrDecoder.java         #   ZXing 本地解码二维码
│        │  ├─ Prefs.java             #   SharedPreferences
│        │  └─ Ui.java                #   界面样式工具
│        └─ res/
│           ├─ drawable/ic_launcher.xml  # 矢量应用图标（纯文本，无位图）
│           └─ values/strings.xml        # 应用名“打印助手”
├─ tests/
│  ├─ test_pc_unit.py                 # 单元测试（纯标准库）：清洗/存储/打印动词/回退恢复
│  ├─ selftest.py                     # 端到端自测：起真实服务，全链路 HTTP/UDP 校验
│  └─ smoke_exe.py                    # 打包后 PrintBridge.exe 的冒烟测试
├─ scripts/check_signing.sh           # 在 Actions 之外本地复现“临时证书生成 + 校验”逻辑（可选）
├─ docs/USAGE.md                      # 详细使用说明
├─ README.md
└─ .gitignore
```

## CI / CD 说明（`.github/workflows/ci-release.yml`）

- **触发**：push 到 `main`、推送 `v*` 标签、`workflow_dispatch` 手动触发；权限 `contents: write`。
- **Job 1 `pc`（windows-latest）**：安装 Python 3.12 → 单元测试 → 确认虚拟打印机 `Microsoft Print to PDF` → `tests/selftest.py --printer "Microsoft Print to PDF"` 端到端自测 → PyInstaller 打包 `PrintBridge.exe` → 启动打包后的 exe 做冒烟测试 → 生成 `PrintBridge-PC.zip`（内含 exe 与使用说明）→ 上传 artifact。
- **Job 2 `android`（ubuntu-latest）**：JDK 17 → Android SDK（platform 34、build-tools 34.0.0）→ 安装 Gradle 8.9 并缓存 → 准备签名证书（Secrets 优先，否则 `keytool` 临时生成）→ `gradle assembleRelease` → `apksigner verify --print-certs` 校验（未签名时自动 zipalign + apksigner 兜底签名）→ 重命名 `PrintBridge.apk` → 上传 artifact。
- **Job 3 `release`（needs 前两个，仅 `v*` 标签）**：下载两个 artifact → 生成 `SHA256SUMS.txt` → 写入 Release 说明（版本号、下载方式、安装步骤、签名方式、常见问题对照）→ `gh release create` 上传 `PrintBridge-PC.zip`、`PrintBridge.apk`、`USAGE.md`、`SHA256SUMS.txt`（已存在同标签 Release 时改用 `gh release upload --clobber` + `gh release edit`）。

### 自测覆盖内容（任何一步失败工作流变红）

`tests/selftest.py` 会以子进程启动真实服务（`--virtual-print`，打印机列表来自真实 Windows，含 `Microsoft Print to PDF`），依次校验：

1. `GET /api/ping` 返回服务名/版本/是否需要配对，且不泄露配对码；
2. `GET /` 网页测试页可访问；
3. 错误配对码 → `403` 且中文 error；
4. 正确配对码 → `200` + 64 位 hex token；
5. 无/错 token 访问 `/api/printers` → `401`；
6. 取打印机：至少 1 台，字段齐全，存在 `Microsoft Print to PDF`；
7. 初始 `/api/jobs` 为空；
8. 不支持类型 `.exe` → `415`；打印机不存在 → `404`；200MB → `413`；份数 0 → `400`（且都在读取请求体前就拒绝）；
9. 上传打印中文/空格/括号文件名（2 份）→ `200`、`已提交打印队列`、内容完整落盘、无 `.part` 残留；
10. 路径穿越文件名 `..\..\季度 总结 (1).txt` 被清洗为 `季度 总结 (1).txt`，spool 外没有写入；
11. 大写扩展名 `.PDF` 正常；
12. `/api/jobs` 返回 3 条、最新在前、字段与内容正确；
13. UDP 发现：发探测包收到含正确 `http_port` 的响应，且不含配对码；
14. 日志文件已生成。

> 关于“虚拟打印”：CI 中通过 `--virtual-print` 后端完成“校验目标打印机并提交”这一步（返回“已提交打印队列”），不会真正弹出 PDF 保存对话框或出纸；`print` / `printto` / 临时切换默认打印机 / 恢复 / 失败回传系统错误原文等真实调用链路由 `tests/test_pc_unit.py` 中的假 Shell 后端逐条覆盖。真实出纸请在连着打印机的 Windows 上验证（见“验收自查”）。

### 配置正式签名 Secrets（可选）

仓库 `Settings → Secrets and variables → Actions → New repository secret`：

| Secret | 内容 |
| --- | --- |
| `ANDROID_KEYSTORE_BASE64` | keystore 文件的 base64：`base64 -w0 release.jks`（Windows：`certutil -encode release.jks - \| findstr /v CERTIFICATE \| ...` 或 PowerShell `[Convert]::ToBase64String([IO.File]::ReadAllBytes("release.jks"))`） |
| `KEYSTORE_PASSWORD` | keystore 密码 |
| `KEY_ALIAS` | 密钥别名 |
| `KEY_PASSWORD` | 密钥密码（不填则默认与 keystore 密码相同） |

四个都不配置也能出包（临时签名）。**仓库与工作流中不保存任何密码或 keystore**：keystore 只存在于 Actions 运行器的临时目录。

### 维护者：如何发一个新版本

```bash
# 1) 登录 GitHub（任选其一）：浏览器 gh auth login，或配置 SSH key / PAT
# 2) 在仓库根目录
git clone https://github.com/yijkehjd/PrintBridge.git && cd PrintBridge
# 3) 改版本号（pc/printbridge/__init__.py 与 utils.py 的 VERSION、工作流 env.APP_VERSION、android app/build.gradle 默认值）
git add -A && git commit -m "chore: bump version to 1.1.0" && git push origin main
git tag v1.1.0 && git push origin v1.1.0   # 推送 v* 标签后自动构建 + 测试 + 发布 Release
```

只想手动跑一次构建（不发 Release）：在 Actions 页面选择 “CI & Release” → “Run workflow”，或 `gh workflow run ci-release.yml`。

## 验收自查（拿到成品后逐条验证）

1. **能直接下载**：打开 Releases，`PrintBridge-PC.zip` 与 `PrintBridge.apk` 均可直接下载，无需本地编译。
2. **Actions 全绿**：最近一次运行三个 job（或 main 分支上的 `pc` + `android`）全部成功；日志中可看到 `[RESULT] 自测全部通过：47 项检查`、`Verifies`（apksigner 校验通过）以及 exe 冒烟通过。
3. **电脑端**：解压 zip 到一台已装打印机驱动的 Windows 10/11（64 位），双击 `PrintBridge.exe`，界面显示 IP、HTTP 端口、6 位配对码、系统默认打印机与打印机列表、最近任务（空）；手机浏览器打开 `http://电脑IP:8765` 能看到测试页。
4. **手机端主流程**：安装 APK → 与电脑同一 WiFi → 自动发现出现电脑（或手填 IP:端口）→ 输入配对码 → 选 PDF/图片 → 选打印机、份数 → 开始打印 → 电脑端出现任务、打印机出纸；杀掉 App 重开，无需再配对。
5. **异常路径**：中文/空格/括号文件名正常；断网/关电脑端/错配对码/超过 100MB 的大文件/不支持的类型，均有对应中文提示且 App 不闪退。
6. **指定非默认打印机与失败原文**：手机端下拉框切换到非默认打印机可正常打印；把默认打印机的“打印处理器/驱动”弄坏或选一个离线打印机时，手机端“结果”里能看到 Windows 系统错误原文（`错误码 + 描述`）或“未检测到可打印 .docx 的程序…”等明确原因。

## 安全说明

- `token`：32 字节随机 hex（`secrets.token_hex(32)`），电脑端只存 SHA-256 摘要；最多保留 40 个已配对设备；重新生成配对码会清空全部 token。
- 配对码：6 位数字，持久化在 `data/config.json`，可在界面一键重置。
- 手机端把 `token + 地址 + 配对码` 存在本机 `SharedPreferences`，仅用于自动重配；App 不上传任何数据到外网，也没有外网请求代码。
- 所有数据均在电脑端程序目录 `data/`：`config.json`（端口/配对码/token 摘要）、`jobs.json`（最近 300 条任务，界面/接口展示最近 20 条）、`spool/`（上传文件暂存，保留最近 30 份自动清理）、`logs/printbridge.log`（1MB 滚动 ×5）。
- 如果程序目录不可写（如放在 `Program Files`），数据目录自动退到 `%LOCALAPPDATA%\PrintBridge\data`。

## 本地开发与测试（仅维护者需要，普通用户请直接下载 Release）

```bash
pip install -r pc/requirements.txt
python pc/make_icon.py                                         # 生成 assets/printbridge.ico（打包前）
python -m unittest discover -s tests -p "test_pc_unit.py" -v   # 单元测试
python tests/selftest.py -v                                    # 端到端自测（自动选一台打印机）
python pc/main.py                                              # 源码方式启动 GUI
cd android && gradle assembleDebug                             # 本地构建调试 APK（需 JDK 17 + Android SDK 34 + Gradle 8.9）
```

> 仓库不提交任何二进制文件：APK / exe / 图标全部由 CI（或本地脚本）在构建时生成。

## 已知边界

- 打印结果以“Windows 是否接受打印指令（已提交打印队列）”为准，不等于纸张一定成功输出（缺纸、卡纸、脱机等由打印机/Windows 打印队列负责，可在任务结果或系统打印队列中查看）。
- 非默认打印机的 `printto` 行为取决于文件关联程序是否注册了该动词；失败时自动回退到“临时切换默认打印机 → print → 恢复”，切换期间（约 1~2 秒）电脑上其他程序发起的打印也会走临时默认打印机。
- “扫码”使用系统相机拍一张缩略图再本地解码（不申请相机权限）；若拍糊了会提示重拍或手动输入，不影响手动流程。
- 网页测试页、手机 App 与电脑端均为中文界面；系统错误原文按 Windows 显示语言返回。

## License

MIT
