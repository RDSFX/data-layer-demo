# data-layer

采集招聘快照和快讯窗口，按源清洗、体检、重放，再按域汇总各源的当前批次。使用 Python 3.11+ 标准库，单机串行执行，显式以 UTF-8 读写文件，无需数据库、控制台或后台服务。

```text
bin/flow       命令行入口
runner/        共享运行器
packages/      源包配置，默认发布位置也在这里
tests/         验收脚本
catalog.json   运行时生成的目录表，记录版本和当前批次
runs/          运行时生成的各源批次
summary.json   按域汇总时生成
```

| 源包 | 域 | 模式 | 协议 / 适配器 |
|---|---|---|---|
| [demo_jobs](packages/demo_jobs/) | recruitment | snapshot | GET，HTML 内嵌 JSON、游标翻页、按 ID 取详情 |
| [heytea_jobs](packages/heytea_jobs/) | recruitment | snapshot | 北森 `beisen`，`functional` 渠道，POST 每页 20 条 |
| [mindray_jobs](packages/mindray_jobs/) | recruitment | snapshot | 北森 `beisen`，`all` 渠道，POST 每页 50 条 |
| [demo_news](packages/demo_news/) | news | window | GET，`api` 游标翻页，固定 2 页 |
| [panews_news](packages/panews_news/) | news | window | GET，`api` + `panews` 按 `take/skip` 取 2 页 |

## 快速开始

在项目根目录发布喜茶源包、采集职位并汇总。第二条访问真实站点，成功后再执行第三条，结果在 `work/summary.json`。

```bash
python3 -B -X utf8 bin/flow --package packages/heytea_jobs --publish --catalog work/catalog.json
python3 -B -X utf8 work/packages/heytea_jobs/v1/bin/flow --base-url https://heytea.zhiye.com --catalog work/catalog.json
python3 -B -X utf8 bin/flow --aggregate recruitment --catalog work/catalog.json
```

[配置说明](docs/配置说明.md) · [使用说明](docs/使用说明.md) · [事件树](docs/事件树.md) · [工作流](docs/工作流.md)
