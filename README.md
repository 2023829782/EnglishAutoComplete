一款纯本地、极简、高颜值的 Windows 英文自动补全工具。A pure local, minimalist, and high-visual Windows English auto-completion tool
模仿拼音输入法的交互体验，仅支持 Windows 10 / 11
使用了AI工具并经人工调试

<img width="923" height="86" alt="Desktop 2026 11 06 - 16 15 37 01 - frame at 0m2s" src="https://github.com/user-attachments/assets/317e538b-a3ca-4de1-8165-133df1202f51" />

- **丝滑补全**：输入字母即刻弹出候选框，支持 `Tab`、`空格` 或数字键快速上屏。
- **现代UI**：提供候选框皮肤
- **智能学习**：常用词动态排序
- **模糊匹配**：拼写错误也能智能猜测（如 `recieve` -> `receive`）。
- **智能撤销**：上屏后如果不满意，按一下退格键即可瞬间恢复，继续选择。
- **隐私安全**：纯离线运行，不收集任何数据；自动在密码框/敏感输入框禁用。
- **可定制**：支持自定义词库导入导出、触发延迟、最大候选词数量。

<img width="662" height="732" alt="屏幕截图 2026-11-06 162332" src="https://github.com/user-attachments/assets/dd32c45e-74d7-4587-9792-cfdee489d621" />

## 普通用户：如何使用？

1. 点击本页面右侧的 **[Releases](https://github.com/2023829782/EnglishAutoComplete/releases)** 
2. 下载最新版本的 `EnglishAutoComplete.zip` 压缩包。
3. 解压到任意文件夹，**双击 `EnglishAutoComplete.exe` 即可运行**。
4. 词库可选择

> ⚠️ **重要提示：关于杀毒软件误报**
> 本软件底层使用了 `keyboard` 库监听全局按键，并调用 Windows API (`SendInput`) 模拟输入，此原理与所有输入法相同。由于个人开源项目未购买代码签名证书，部分杀毒软件（如 360、Windows Defender）极大概率会误报。**这是纯误报**。您可以审查源码后自行编译

本项目使用了英语词频数据，修改自 **Hermit Dave** 创建的 **FrequencyWords** 项目中的 `en_50k.txt` 文件
(https://github.com/hermitdave/FrequencyWords)。

原始数据依据 **CC BY-SA 4.0** 许可证授权
(https://creativecommons.org/licenses/by-sa/4.0/)。

**本项目中的词语文件（如 20K.txt / 50K.txt）均为对该原始数据的修改版本，并非原文件。**
修改后的数据文件同样依据 **CC BY-SA 4.0** 许可证提供。