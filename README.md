# 浙江大学计算机学院 2027 新年晚会互动系统

晚会现场的大屏、观众手机页与管理后台。包含三轮抽奖和两轮游戏：趣味问答、歌词接龙。后端使用 Python 标准库，页面使用原生 HTML、CSS 和 JavaScript。

## 页面与流程

| 地址 | 用途 |
| --- | --- |
| `/screen` | 现场大屏，显示动态二维码、弹幕、题目和结果 |
| `/join` | 观众发送祝福、愿望，或查收第三轮礼物 |
| `/game` | 观众参与趣味问答或歌词接龙 |
| `/admin` | 管理员设置轮次、名单、礼物池、题目进度和抽奖 |

观众需扫描大屏上定时更新的二维码，再用姓名和学号验证。第三轮查收礼物后自动参与抽奖。游戏按答对题数排序，同分按用时排序，前 30 名获奖。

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

然后打开 `http://localhost:8080/screen`。首次运行会在 `data/` 中生成示例名单和默认礼物池。正式活动请从管理后台导入真实名单。`data/` 包含姓名、学号、答案和抽奖记录，已被 Git 忽略。

## 配置与部署

| 环境变量 | 说明 |
| --- | --- |
| `PORT` | HTTP 监听端口，默认 `80`；本地建议用 `8080` |
| `ADMIN_TOKEN` | 后台口令；生产环境必须显式设置强口令 |
| `SCREEN_TOKEN` | 可选，大屏获取动态二维码的专用凭证 |
| `PRESENCE_SECRET` | 签发现场扫码凭证的密钥；未设置时使用 `ADMIN_TOKEN` |

生产服务的示例 unit 在 [`deploy/ny-lottery.service`](deploy/ny-lottery.service)。将真实凭证放在服务器的 `/etc/ny-lottery.env`，不要提交到仓库。部署代码时保留服务器上的 `data/`；其文件由运行中的服务管理。推送 GitHub 不会自动更新线上服务。

## 开发与验证

```bash
python -m py_compile app.py
python loadtest/test_journal.py
```

第二条命令验证游戏参与和交卷记录在重启后的恢复。并发压测脚本及隔离运行方式见 [`loadtest/README.md`](loadtest/README.md)。提交与代码评审约定见 [`CONTRIBUTING.md`](CONTRIBUTING.md)。
