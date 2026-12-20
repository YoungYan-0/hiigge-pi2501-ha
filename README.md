# Hiigge 雪仓 PI2501 接入 Home Assistant

国区雪仓的非官方适配，采用 **HA OS 本地应用 + 模板实体 + 可选 HomeKit Bridge**。适用于希望在一个面板上查看下一餐、食盆和故障状态的家庭。需要 Hiigge 云服务。原有定时餐仍由设备和 Hiigge 管理。

| 能力 | Home Assistant | 苹果「家庭」 |
| --- | --- | --- |
| 食盆克重、下一餐、计划、最近上报时间 | 支持 | 网桥没有对应的原生数值类型 |
| 缺粮、卡粮 | 两个独立故障传感器 | 两个接触式感应器，可单独开启通知 |
| 电量、童锁、干燥盒、食盆和称重故障 | 支持 | 电量关联到异常提醒开关 |
| 手动刷新、HA 站内异常提醒 | 支持 | 刷新和提醒开关 |
| 可选手动加餐 | 先申请，再确认一份，支持取消 | 三个独立的瞬时开关 |

## 先了解适用范围

- 实测环境为 HA OS、aarch64 和 HA Core 2026.12.2。当前 Dockerfile 固定使用该版本的 qemuarm-64 HA 镜像，镜像体积较大。需要 Supervisor、本地应用目录以及管理应用私有数据的权限。其他架构、HA Container 和 HACS 未验证。
- 设备按国区类型 88、模块 88001 和状态类型 52 匹配。账号中需要恰好一台匹配设备。建议使用单独的家庭成员账号，避免挤掉手机会话。
- **安装默认只读。** 状态和登录走校验证书的 HTTPS。手动加餐需要显式选择。厂商可能通过未启用 TLS 的公网 WebSocket 传输临时连接票据，存在被截获风险。不接受这一风险时请保留默认配置。
- 适配只查询并解析厂商数据。碗重不是储粮量或进食量。上报时间与 HA 读取时间可能相差较久，手动刷新无法强制机器重新称重。缺粮、卡粮提醒也可能延迟，建议保留原厂通知。

## 1. 在可信电脑上准备文件

使用 Python 3.10 或更高版本，在仓库根目录执行。第一次准备会从 [ha-hiigge 固定版本](https://github.com/lzg134679/ha-hiigge/tree/7841af08ca3892a922f3ce8dc437fc3f11afcab1) 下载客户端文件并校验 SHA-256。可用 `--source` 指向同一版本的原始 `custom_components/hiigge/api.py` 离线准备。

```sh
python3 -IB prepare.py
python3 -IB setup_local.py ../pi2501-private --port 8123
```

第二行会在交互式终端请求短信登录，检查设备后写入仓库外的全新目录。端口应填 HA Core 内网 HTTP 端口。只支持 HA 内部可达的 HTTP 服务。若要加餐，在首次调用第二行时加上 `--allow-remote` 并确认风险。授权过程不执行加餐。

**请勿上传生成目录。** 其中的 `grant.json` 含登录令牌、设备标识和私有回调地址。配置文件也含真实 webhook 地址。请使用加密的文件传输方式，保护本地目录与 HA 备份。

## 2. 安装 HA 本地应用

1. 备份 HA 配置。把生成的 `hiigge_pi2501` 整个目录放入 HA OS 的本地应用目录。在应用商店检查更新，安装「Hiigge 雪仓」，暂不启动。
2. 将生成的 `grant.json` 放到该应用独立数据卷的根目录，容器内路径为 `/data/grant.json`，权限设为 `0600`。在实测 HA OS 版本上，该卷对应宿主机的 `/mnt/data/supervisor/apps/data/local_hiigge_pi2501/`。如路径不同，先核对实际挂载。不要把令牌放进源代码、镜像、`www` 或仪表盘。
3. 将生成目录中 `config/` 的文件复制到 HA 的配置目录。参考 [配置片段](examples/configuration.yaml) 合并 `template` 与 `script`。若已使用 `!include`，将条目追加至相应文件，不要重复定义顶层键。仓库的 `ha/` 仅含占位模板。
4. 检查 HA 配置，再重载脚本和模板实体。首次启用尚未加载的集成时按 HA 提示操作。启动本地应用，检查 `sensor.hiigge_sync` 为 `ok` 并核对 `sensor.hiigge_reported`。应用不监听外部端口，通过仅限本地的 webhook 更新 HA。
5. 将 [喂食视图](examples/feeding-view.yaml) 作为一个条目加入仪表盘的 `views` 数组。只读安装可移除手动加餐区域和三个相应脚本。配置使用兼容 YAML 的 JSON 语法。
6. 可选配置 [HomeKit 网桥](examples/homekit.yaml)。已有网桥只合并实体筛选和实体名称，保留原配对。只读安装省略三个加餐脚本。若 HA 因实体重名追加编号，请同步修改对应引用。

## 3. 日常使用

- 服务通常每 4 分钟查询一次，定时餐附近会更频繁。计划按北京时间推算。同步失败时状态可能不可用。打开 HA 异常提醒只控制 HA 站内通知。
- 在苹果「家庭」点房间上方的接触式感应器。**打开代表报警，关上代表恢复**。分别为缺粮与卡粮开启「状态与通知 → 活动通知」。每台接收设备都需开启。离家接收需要家居中枢。
- 启用加餐后，先申请，等 HA 显示「已申请」，在 60 秒内单独确认一份。取消或超时后失效。没有每日配额、额外冷却、空碗或定时餐间隔要求。设备明确上报卡粮、缺粮、食盆或秤故障时会提示先检查。已发送的指令无法撤回。结果不明时请检查设备，程序不会自动重发。
- 不要把申请和确认绑在同一场景或自动化里。它们在家庭成员之间共享，确认代表当前待处理请求。瞬时开关复位只表示脚本已执行。
- 令牌失效时重新执行授权步骤，更新私有数据和相匹配的模板回调配置。停用时停止本地应用，移除相应的网桥条目、卡片、脚本和模板并保护或清理授权文件。

## 本地验证

准备好客户端后可以离线运行。测试使用合成时间、模拟设备和临时目录。不会登录、发短信或出粮。

```sh
python3 -IB -m unittest discover -s tests
python3 -IB tests/simulation.py
```

## 参考与许可

客户端及连接适配源自 [lzg134679/ha-hiigge](https://github.com/lzg134679/ha-hiigge/tree/7841af08ca3892a922f3ce8dc437fc3f11afcab1)，保留 [上游 MIT 许可](app/snow/vendor/LICENSE)。本项目没有随附厂商 App、用户授权文件或家庭数据。请勿在 Issue 中粘贴登录、回调或设备原始报文。

相关文档包括 [HA 应用标准输入](https://www.home-assistant.io/integrations/hassio/#write-data-to-app-stdin)、[模板实体](https://www.home-assistant.io/integrations/template/)、[HomeKit Bridge](https://www.home-assistant.io/integrations/homekit/#supported-integrations) 和 [Apple 配件通知](https://support.apple.com/zh-cn/105042)。
