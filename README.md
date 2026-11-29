# 青荫城市园林绿化智慧养护系统

## 运行工程

需要 Python 3.10+ 和 MySQL 8.0.22+。Windows 可以双击 `启动青荫.cmd`，也可以在本目录执行下列命令。

```powershell
python launch.py
```

启动器会安装缺少的 Python 依赖，初始化独立的 MySQL 实例和演示数据。若 MySQL 安装目录无法自动找到，在启动前设置 `GARDEN_MYSQL_HOME` 指向 MySQL 根目录。Web 默认端口为 8767，MySQL 默认为 33327，数据库为 `urban_garden`。

打开 [青荫首页](http://127.0.0.1:8767/)，进入工作台，在顶部弹窗输入账号和密码。以下本地演示账号使用密码 `Garden2026!`。

| 账号 | 身份与范围 |
| --- | --- |
| `admin` | 系统管理员，管理全市业务、账号和规则 |
| `resource` | 云台区资源管理员，维护本区绿地和古树 |
| `crew` | 清溪公园班组长，处理本班组工单与物料 |
| `pest` | 云台区植保员，上报、审核监测并复核防治效果 |
| `facility` | 云台区运维人员，确认灌溉建议并处理维修 |
| `manager` | 云台区园林管理机构，审核、派单、验收及公示 |
| `public` | 公众账号，浏览公开信息并管理本人申请和反馈 |

打开「台账」查看角色可见的业务，点击详情使用该记录当前状态允许的操作。「功能」中的「运营分析」提供数据库视图，「绿地与认养公示」可在未登录时查询。作业和监测表单接受 PNG、JPEG 和 WebP 的现场影像。

「主页」汇集养护调度、预警、业务图表、值班交接及当前账号有权查看的统计视图和台账。图表可按最近 7、30、90 天筛选，点击有数据的条带可查看对应明细。主页表格最多预览 3 条，点击「全表」可进入完整列表。「功能」内的通知中心按账号保存已读状态，值班交接可打印。

## 新增业务入口

- 「功能 → 运营分析」中可查看「年度绿地与古树资源」「年度病虫害与防治汇总」和「灌溉建议与执行对账」。资源台账按绿地建成年及古树认定年分别归集。独立古树单列，绿地面积不会随古树关联重复累计。
- 在已审核的监测详情中点击「编制防治方案」。园林管理机构审核后，植保人员从方案详情登记实际防治并复核效果。带来源方案的记录可在两边相互追溯。
- 在灌溉建议详情确认一条建议后，点击「登记实际灌溉」。记录保留建议用水、实际用水和差值。每条建议最多登记一次，设施和时间须与原建议匹配。临时灌溉仍可单独登记。
- MySQL 每 5 分钟扫描各协议截至当前所有已到期且欠履约的期次。同一协议、同一期只提醒一次，由协议所属账号和有权限的内部人员查看。补登某一期后关闭该期提醒，通知历史可继续查阅。
- 新账号与成功登录的旧账号使用带随机盐的 bcrypt。旧账号首次用原密码成功登录时完成升级。为兼容较长的 UTF-8 密码，bcrypt 的输入为 SHA-256 摘要的 Base64 编码。 [bcrypt 官方说明](https://github.com/pyca/bcrypt#maximum-password-length)

## 墒情与气象采集

设施详情中的「同步气象墒情」会按所属绿地中心坐标从 Open-Meteo 读取表层模型含水率和未来 24 个预报小时的降雨量。保存时标记为「气象接入」，并由数据库生成灌溉建议。含水率属于模型估算，设备实测单独标记。同步失败时会返回错误，便于值班人员重试。[Open-Meteo 预报 API](https://open-meteo.com/en/docs)

需要周期采集时，在运行服务前传入设施编号。已有服务需重新启动以读取环境变量。未设置设施清单时可在页面手动同步。

```powershell
$env:GARDEN_WEATHER_FACILITIES = 'SS-001,SS-002'
$env:GARDEN_WEATHER_SYNC_MINUTES = '60'
python launch.py
```

实体传感器或网关可调用 `POST /api/sensors/moisture`。服务端通过 `GARDEN_SENSOR_TOKENS` 的 JSON 映射为每个设施绑定独立的 Bearer 密钥，已分配设备密钥的设施由该设备上报驱动。请求字段为 `facility_code`（如 `SS-001`）、`measured_at`（含时区的 ISO 8601 时间，限最近 24 小时）、`moisture`（0–100 的百分比）。收到设备含水率后，服务端采集对应坐标的预报降雨并一起保存。相同时间与含水率的重传会返回原 ID。

```powershell
$gardenDeviceToken = [guid]::NewGuid().ToString('N')
$env:GARDEN_SENSOR_TOKENS = @{ 'SS-001' = $gardenDeviceToken } | ConvertTo-Json -Compress
python launch.py --no-browser
```

将同一密钥配置到网关的 `Authorization: Bearer <密钥>` 请求头。默认 Web 监听本机地址，可由本机网关上报。跨机器设备接入时，可通过 HTTPS 反向代理转发该端点。密钥只保存在本机服务和网关配置中。

## 多源数据接入

在「台账 → 系统管理 → 数据接入与核验」按权限查看各来源、质量状态和关联业务。迁移已有演示库时先运行 `python -m db.start`，再重新启动网页服务。

运行 `python -X utf8 -m db.ingestion_demo` 可向本机服务发送两路设备读数和一张模拟城管来件。现场照片识别从「病虫害监测」详情发起。认养支付从「认养协议」进入，由本人在 Stripe 的页面完成。接入协议、配置和核验方式见[多源数据接入说明](docs/多源数据接入说明.md)。

## 数据库与验证代码

- `db/schema.sql` 定义表、外键、检查约束与索引。`db/views.sql` 定义统计和业务视图，工作台开放 17 个报表。`db/routines.sql` 定义状态约束、库存扣减、通知事件、复壮及灌溉建议等自动逻辑。启动器会迁移旧实例，保留既有数据。
- `catalog.py` 定义持久层字段和角色权限。`repository.py` 执行参数化 SQL 和数据范围检查。`operations.py` 实现事务业务操作。`server.py` 提供 API 和会话。
- `db/queries.sql` 给出六条跨表查询及连接说明。`db/benchmark.py` 使用当前数据执行两组索引实验，验证两种查询结果一致，并输出环境、JSON 执行计划和实测中位耗时。

```powershell
python -X utf8 -m tests.verify
python -X utf8 -m db.benchmark --samples 9
```

集成测试会使用临时 MySQL 实例运行真实约束与事务用例。查询性能输出来自执行该命令的环境。课堂演示数据量较小，可据此核对执行计划和测量流程。

已用旧版本初始化的课程演示库，可运行 `python -X utf8 -m db.repair_demo` 补齐 10 条防治方案与通知已读的验收下限，并补录发生面积正好为 100 平方米的监测。补录方案保持待审核，新增的已读标记只用于演示管理员和旧的演示预警。同一实例可以重复运行。实测记录见[数据库验收测试报告](docs/数据库验收测试报告.md)。

## 备份与恢复

```powershell
python -X utf8 -m db.backup full
python -X utf8 -m db.backup incremental
python -X utf8 -m db.backup drill
```

每周执行一次 `full`，每日执行一次 `incremental`。文件保存在本机 `%LOCALAPPDATA%\UrbanGarden` 内本项目的 `backups` 目录，归档文件加密。保留最近四周的全量及其增量归档，并将加密副本与恢复密钥分别存放在离线位置。二进制日志在 MySQL 中保留 14 天，需在过期前归档。

`drill --snapshot <快照编号>` 将指定全量与该快照已归档的 binlog 恢复到临时实例，对比归档时点的记录数、数据摘要及视图和触发器清单。使用 `--export <新的SQL路径>` 可导出已验证的恢复结果。
