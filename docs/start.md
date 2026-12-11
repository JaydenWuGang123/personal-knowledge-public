# 三分钟上手

## 先体验

打开[在线示例](https://jaydenwugang123.github.io/personal-knowledge-public/)，点「找回上次的解法」。试试「照片备份重命名」，打开原文并确认。换成「照片备份改名」再试一次。

## 建自己的知识库

1. 点[创建自己的知识库](https://github.com/JaydenWuGang123/personal-knowledge-public/generate)，登录 GitHub，给仓库起名。准备写私人内容时，选择 **Private**。
2. 在新仓库点 **Code → Download ZIP**，解压后在根目录打开终端。也可以直接打开「知识库模板」文件夹，先用 Markdown 笔记和解法搜索。
3. 在 macOS 或 Linux 上安装 Python 3.11 及以上和 Obsidian 桌面版，然后运行下面的命令。

```sh
python3 -B 知行工作台/onboard.py init --example
```

在 Obsidian 选择「打开文件夹作为仓库」，选择命令打印的文件夹。确认信任模板后，启用该库自带的「知行 · 个人智能体」和「个人知识星图」。在命令面板运行「打开个人知识星图」。新建一篇带有 `[[首页]]` 的笔记，星图会显示新节点及关联，选中节点即可打开原文。

## 采纳第一条经验

在命令面板运行「打开个人智能体」。从收件箱打开《用三张副本验证批量重命名》，点「在 Obsidian 打开」核对原文。回到工作台点「采纳」和「确认采纳」。回到终端执行以下命令，然后从《首页》打开「TIL 看板」。如果没有看到表格，检查 Obsidian 的核心插件「Bases」是否已启用。

```sh
python3 -B 知行工作台/onboard.py cycle
```

工作台在本机读取快照。重复执行命令会复核同一份审批，TIL 看板仍只有一条。示例数据、笔记和状态存放在 `知行工作区/` 下，该目录默认由 Git 忽略。

下次遇到类似问题，从工作台打开「找回解法」，输入「照片怎么批量重命名」。选中已采纳的经验后，可读到适用条件、做法和实测结果，再点「在 Obsidian 打开」核对原文。

## 写第一篇

在《实测解法》的「已经验证的解法」章节写下适用条件和操作，另起一段记录「实测结果」。准备单独的空白库时，在 `init` 时去掉 `--example`，并用全局参数 `--workspace` 选择新目录。之后的 `cycle` 使用同一个 `--workspace`。

本地星图和样例审批可离线使用。模板借鉴 Kepano 将笔记库直接交给 Obsidian 的方式，再用一次初始化配置星图和经验审批。工作台可选用锁定版本的 Hermes 和 Qwen 本地模型提炼自己的经验。跨设备同步、自动采集和常开主机需要单独部署。[Kepano 模板](https://github.com/kepano/kepano-obsidian#get-started) · [本地推理说明](../知行工作台/README.md) · [架构与部署边界](architecture.md)

## 修改模板时运行验收

在仓库根目录运行 `python3 -B 知行工作台/test_onboard.py -v`。测试用虚构笔记检查初始化、损坏插件拒绝启动、审批去重，以及默认工作区是否已被 Git 忽略。GitHub 上的提交和拉取请求会运行同一个命令。
