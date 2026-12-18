# CogContinuum — 分布式认知连续性基础设施

[English](README.md) · [部署手册](COMMUNITY.md) · [完整技术参考](REFERENCE.md) · [贡献指南](CONTRIBUTING.md) · [工程规范](AGENTS.md)

**保存认知，跨越模型。** CogContinuum 的目标是让不同模型、独立认知主体、记忆节点、推理节点与证据节点在明确授权下协作。模型是可替换的推理引擎，不是目标、约束、责任及证据的唯一存储位置。目前已具备本地认知和 Passport 交换能力；公网联邦网络尚未完成。

| 部署版本 | 适合人群 | 主要能力 |
| --- | --- | --- |
| Core 轻量版 | 普通 CPU、低成本设备 | Python 标准库；本地认知、Passport、离线自检 |
| Full 完整版 | MCP 客户端、开发者 | 完整认知与记忆、向量检索、本地 MCP/HTTP |
| Docker 容器版 | 独立节点部署者 | Core 与 Full 两种构建目标、非 root、独立存储 |
| Model Lab 实验版 | AI 模型研究者 | 自愿且明确授权的本地模型对照实验 |
| Federation 联邦参考版 | 分布式协议研究者 | [独立扩展](extensions/federation/README.md)：本地签名交换、授权撤销与执行承诺治理，不能作为公网服务部署 |

以上为同一个代码库的部署配置，不是互不兼容的分支版本。

## 轻量版（无需第三方 Python 运行依赖）

```sh
git clone https://github.com/chinaofwarrior/CogContinuum.git
cd CogContinuum
python -I -S run_server.py --core node-check
python -I -S run_server.py --core --help
```

仅需 Python 3.10–3.12，不需要 GPU、API Key 或模型下载。Core 不启动 MCP 服务、不提供向量检索。真实 Passport 操作通过交互式确认授权，不能把自检当成真实网络或模型评测。

## 完整版

```sh
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install .
cogcontinuum node-check
cogcontinuum mcp-check
```

旧命令 `memery` 仍有效。MCP 客户端使用虚拟环境内 `cogcontinuum` 或 `memery` 的绝对路径，参数 `--stdio`。每个独立用户使用不同的私有配置与数据目录。HTTP 只允许回环地址，必须遵守[现有授权边界](REFERENCE.md#local-http-owner-boundary)，不可向公网开放所有者服务。

## 容器版

```sh
docker build --target core -t cogcontinuum:core .
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges cogcontinuum:core
docker build -t cogcontinuum:full .
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges cogcontinuum:full mcp-check
```

实际长期运行请参考[部署手册](COMMUNITY.md)，为每个节点分配独立卷；不共享私有数据库或 Docker socket。不声称已发布公共镜像。

## 模型实验与社区参与

安装完整版后，在可信本地模型服务运行时，从源码目录执行 `python -m examples.run_local_transfer --help`。实验仅使用公共合成数据，要求逐次审查并批准精确请求、目的地和预算，不自动调用外部模型。

欢迎普通电脑用户、服务器及 GPU 志愿者、模型研究者、安全研究者、开发者和文档贡献者自愿参与。无需购买指定模型、捐献算力、上传私人记忆或提供密钥。请在 [Issues](https://github.com/chinaofwarrior/CogContinuum/issues) 提交经过脱敏的平台、源码 SHA 和汇总测试结果。

创建者倡导爱、敬神、爱人如己；项目以诚实、谦卑、隐私、同意及权限边界落实这些价值，欢迎不同背景及信念的人贡献。保留 Apache-2.0 许可证和上游声明。

## 独立网络扩展

[联邦协议](extensions/federation/README.md)、[网络认知评测](extensions/network_eval/README.md)、[PoCC 测试积分经济](extensions/economy/README.md) 可分别安装，核心项目不依赖它们。测试积分不是代币或真实收益承诺。联合认知评测目前是签名合成贡献与现有回放算法的参考实现，尚未形成真实模型或远程网络收益证据。

## 尚未完成

独立扩展已提供本地 Ed25519 身份、可撤销授权、签名因果事件日志和单权威承诺交接。已增加单事件双向 TLS 私网传输参考实现，但真实跨机器验收、跨节点撤销传播、分区安全的外部执行、独立证据真实性验证、真实跨模型网络智能对照实验仍未完成。测试通过不能证明这些目标已实现。详细接口与信任边界见 [REFERENCE.md](REFERENCE.md)。

## 认知一致性开发规范
[认知连续性与证据治理规范](COGNITIVE_CONTINUITY.md) 是下一轮开发的正式约束：历史裁决必须约束当前工程行为，认知修订必须有证据，审计必须追溯AI自身指令，验收必须区分代码、接线、运行和目标实证。该规范是开发要求，不代表全部能力已经实现。
