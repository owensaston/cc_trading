# ADR-0001：模块化单体与 Windows 同机运行边界

- 状态：Accepted
- 日期：2026-08-01

## 背景

核心要求使用 C++，研究和策略要求使用 Python，基础服务可在 WSL2/Docker 中运行。项目由个人维护、只处理日频数据、主机内存 16GB，并且首要目标是可理解、可调试和可复现，而不是独立扩缩每个服务。

## 决策

- 采用模块化单体领域模型，耗时和不受控代码通过独立任务 Worker 进程隔离。
- C++ 核心构建为共享领域库、CLI 和 pybind11 扩展；Windows Python 3.12 Worker 通过 pybind11 调用。
- FastAPI 与 Worker 是独立 Windows 进程。API 只受理和查询任务，不在请求进程执行回测。
- PostgreSQL、Redis 和可选 MLflow 运行在 Docker Desktop/WSL2。
- Web 只调用 FastAPI REST/SSE；不直连 C++、数据库或文件系统。

## 结果

正面：

- 避免 Windows C++ 与 WSL Python 之间的首期 gRPC/部署复杂度。
- C++/Python 调试路径短，且 CLI 可独立验证核心。
- Worker 崩溃不影响 API，模块仍可在将来按边界拆分。

代价：

- Windows Python 扩展必须与 MSVC/Python ABI 严格匹配。
- Python 研究服务暂不具备 Linux 容器完全一致的运行环境。
- 自由模式策略仍有本机权限风险，需要进程隔离和审批门禁。

## 被否决方案

- Windows C++ 服务 + WSL/Docker Python 通过 gRPC：边界清晰，但首期协议、部署、重连和诊断成本过高。
- 全部 Linux 容器化：部署一致，但违背 C++ Windows 原生调试偏好，并增加 NAS 挂载差异。
- 所有逻辑在 FastAPI 进程内：简单但无法隔离长任务和崩溃。
