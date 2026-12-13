# EnglishAutoComplete

一款纯本地的 Windows 英文单词自动补全工具，交互方式和拼音输入法类似：输入几个字母，候选框就弹出来，选中即上屏。仅支持 Windows 10 / 11。
使用 AI 工具并经人工调试。

<img width="556" height="78" alt="2" src="https://github.com/user-attachments/assets/eba1d5d2-4508-4b70-a443-6991f3f393f4" />


<img width="662" height="732" alt="屏幕截图 2026-11-06 162332" src="https://github.com/user-attachments/assets/dd32c45e-74d7-4587-9792-cfdee489d621" />

## 主要功能

- 输入即提示：达到最小触发长度就弹出候选框，数字键、Tab 或空格上屏。
- 使用频率学习：常用词自动往前排，学习数据单独保存，不改动原词库。
- 模糊匹配：拼错也能猜出来，例如 recieve → receive。
- 智能撤销（可在设置中开启）：上屏后按一下退格，撤回这次补全，回到原来的拼写。
- 隐私安全：完全离线运行，不联网、不收集数据；在密码框和敏感输入框自动禁用。
- 可定制：候选框皮肤、字号、留白、触发延迟、最大候选数、自定义词汇、暂停快捷键。
- 多语言界面：中文、English、日本語、한국어、Français、Deutsch、Español。

## 使用方法

1. 在 [Releases](https://github.com/2023829782/EnglishAutoComplete/releases) 下载最新版本的 `EnglishAutoComplete.zip`。
2. 解压到任意文件夹，双击 `EnglishAutoComplete.exe` 运行。
3. 双击托盘图标打开设置，按需调整后点“保存并应用”。
4. 关掉设置窗口程序仍在后台运行，要完全退出请用托盘菜单里的“退出”。

## 说明

- 词库：默认读取 `data/20k.txt`，可在设置的“词库与配置”页更换。
- 自定义词汇：支持大小写，输入 `iPhone` 就显示 `iPhone`。
- 快捷键：默认不占用任何快捷键，可在设置里录制，用于暂停/恢复补全。
- 杀毒软件误报：程序用 `keyboard` 库监听全局按键，并调用 Windows API（`SendInput`）模拟输入，原理与所有输入法相同。由于个人开源项目没有购买代码签名证书，部分杀毒软件可能误报，这属于误报，可以审查源码后自行编译。

## 词频数据

英语词频数据修改自 Hermit Dave 的 FrequencyWords 项目中的 `en_50k.txt`：
https://github.com/hermitdave/FrequencyWords

原始数据依据 CC BY-SA 4.0 授权：
https://creativecommons.org/licenses/by-sa/4.0/

本项目中的词库文件（如 `20K.txt`、`50K.txt`）均为对该数据的修改版本，同样依据 CC BY-SA 4.0 提供。
