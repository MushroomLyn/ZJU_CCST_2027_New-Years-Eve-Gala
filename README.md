# 浙江大学计算机学院 2027 新年晚会大屏互动系统

晚会现场的大屏、观众手机页与管理后台。当前现场流程使用三等奖抽奖和两轮游戏。后端使用 Python 标准库，页面使用原生 HTML、CSS 和 JavaScript。

## 页面与流程

| 地址 | 用途 |
| --- | --- |
| `/screen` | 现场大屏，显示动态二维码、弹幕、题目和结果 |
| `/join` | 观众发送三等奖抽奖祝福 |
| `/game` | 观众参与趣味问答或歌词接龙 |
| `/admin` | 管理员控制三等奖抽奖、两轮游戏和领奖令牌核验 |

观众需扫描大屏上定时更新的二维码。三等奖抽奖填写昵称并发送祝福即可参与；两轮游戏只需填写昵称，首次交卷成功后获得令牌。昵称可以重复，唯一令牌用于中奖核对和领奖，观众应在手机页复制或下载保存。游戏在已交卷的参与者中按答对题数排序，同分按用时排序，前 30 名获奖。

旧的第二、三轮抽奖接口与数据格式仍保留，用于兼容已有状态；当前管理员页面仅提供三等奖抽奖和两轮游戏的控制入口。

三等奖在同一场次内分两批开奖，先抽 30 人，再抽 20 人。第二批排除第一批中奖令牌。后台开奖按钮按批次自动更新，人数不足时保留本批名额。两批之间使用“继续收集”，大屏每次展示当前批次的昵称和脱敏令牌。“切到三等奖抽奖”在暂停或其他环节后使用会开启新场次，清空本场中奖名单和批次进度。

## 本地运行

需要 Python 3.10 或更高版本；主服务没有第三方 Python 依赖。在仓库根目录运行：

macOS / Linux：

```bash
PORT=8080 ADMIN_TOKEN=请设置本地口令 python3 app.py
```

Windows PowerShell：

```powershell
$env:PORT = '8080'
$env:ADMIN_TOKEN = '请设置本地口令'
python app.py
```

然后打开 `http://localhost:8080/screen`。首次运行会在 `data/` 中生成示例名单和默认礼物池。`data/` 包含姓名、学号、答案、领奖令牌和抽奖记录，已被 Git 忽略。令牌不会通过公开状态接口或大屏广播；工作人员在 `/admin` 的“领奖令牌核验”中验证并登记已领奖。

## 配置与部署

| 环境变量 | 说明 |
| --- | --- |
| `PORT` | HTTP 监听端口，默认 `80`；本地建议用 `8080` |
| `ADMIN_TOKEN` | 后台口令；生产环境必须显式设置强口令 |
| `SCREEN_TOKEN` | 可选，大屏获取动态二维码的专用凭证 |
| `PRESENCE_SECRET` | 签发现场扫码凭证的密钥；未设置时使用 `ADMIN_TOKEN` |

生产服务的示例 unit 在 [`deploy/ny-lottery.service`](deploy/ny-lottery.service)。将真实凭证放在服务器的 `/etc/ny-lottery.env`，不要提交到仓库。部署代码时保留服务器上的 `data/`；其文件由运行中的服务管理。推送 GitHub 不会自动更新线上服务。

大屏背景使用 3840 × 2160 WebP，图片资源缓存 24 小时并支持 ETag 校验。抽奖页和两轮游戏的入口、胜利名单背景均使用压缩后的 WebP，并在低优先级预取游戏背景；游戏入口二维码仍由页面动态生成。替换图片时使用新文件名，避免浏览器继续显示缓存。页面、脚本、现场状态和二维码凭证接口不缓存。二维码使用仓库内的 qrcode-generator 1.4.4 在浏览器中生成，许可证见 [qrcode.LICENSE.txt](static/qrcode.LICENSE.txt)。

## 开发与验证

```bash
python -m py_compile app.py
python loadtest/test_journal.py
python loadtest/test_claim_flow.py
```

后两条命令验证记录恢复、重复昵称、令牌保密、抽奖和领奖核验。并发压测脚本及隔离运行方式见 [`loadtest/README.md`](loadtest/README.md)。提交与代码评审约定见 [`CONTRIBUTING.md`](CONTRIBUTING.md)。
