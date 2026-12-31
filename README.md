# DSH Team

Codex 拆分任务、检查结果，DeepSeek Harness 执行任务。支持依赖调度、预算控制、断点恢复和本地看板。

## 安装

适用于 Windows，需 Python 3.14、Git、Codex CLI 和已登录的 DeepSeek Harness。将 dsh.cmd 加入 PATH，或设置环境变量 DSH_TEAM_CLI 指向它的完整路径。

在仓库根目录运行 PowerShell 命令。

```powershell
.\Deploy.ps1 Verify
.\Deploy.ps1 Install
```

已有安装使用 Upgrade。重启 Codex 后输入「团队模式，检查这个项目的测试结果，由你验收」。[更多示例](docs/examples.md)

## 协作

- team_run 提交任务，parallel=1 串行执行。team_console 打开看板。控制台链接含操作权限，请勿转发。
- team_cooperate 默认预览。autonomy=true 开启成员接单、按轮协商、只读扩编和依赖调整。独立测试与评审使用新会话。
- 模型用量按事件上报，可能超过预算。文件任务的跨任务会话复用仍需实机验证。验收后用 team_export 导出，不自动覆盖项目。

## 测试

安装锁定依赖后，在仓库根目录执行。

```powershell
$env:PYTHONPATH = "$PWD\src"
py -3.14 -m unittest discover -s tests
```

## 模型来源

本地模型来自 https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781 ，基座 https://huggingface.co/BAAI/bge-small-zh-v1.5 。取 tokenizer.json 与 onnx/model_quantized.onnx 放在 models 下，后者命名为 model.onnx。加载前校验 semantic.py 中的 SHA-256。推理使用 ONNX Runtime CPU，不上传检索内容。DSH 官方 Headless 说明 https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/headless/README.md 。
