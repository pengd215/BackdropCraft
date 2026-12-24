# BackdropCraft Windows 本机部署

当用户发来此仓库链接并要求安装或启动 BackdropCraft 时，目标是在该用户的 Windows 10/11 x64 电脑上打开独立工作台，桌面留下「BackdropCraft」图标。开发、审查和普通问答不需要触发安装。

1. 在目标电脑操作。下载官方仓库根目录的 [Install-BackdropCraft.ps1](https://raw.githubusercontent.com/pengd215/BackdropCraft/main/Install-BackdropCraft.ps1) 到临时文件夹，或使用已有的可信仓库副本。用 PowerShell 可执行 `Invoke-WebRequest -UseBasicParsing -Uri https://raw.githubusercontent.com/pengd215/BackdropCraft/main/Install-BackdropCraft.ps1 -OutFile .\Install-BackdropCraft.ps1`。核对脚本来源及安装步骤。仅需这个文件，无需 Git、Python、Node.js 或源码编译。联网安装依赖最新稳定 Release 同时提供 `BackdropCraft-windows-x64.zip` 和 `BackdropCraft-windows-x64.zip.sha256`。
2. 打开 64 位 PowerShell，在脚本所在目录执行 `powershell.exe -NoProfile -File .\Install-BackdropCraft.ps1`。脚本会校验下载、检查运行环境、在当前用户的应用目录安装并创建快捷方式。若用户允许安装运行依赖，可加 `-InstallRuntime`，缺少 WebView2 时才会安装微软签名的运行时。遵守本机脚本执行策略。
3. 如果用户已经提供本地发布包和可信 SHA256，可改用 `.\Install-BackdropCraft.ps1 -ArchivePath <ZIP完整路径> -Sha256 <64位摘要>`。缺少附件、校验不符或不支持该平台时报告具体情况，保留原程序与数据。不要把浏览器版当成已安装的桌面版。
4. 检查桌面快捷方式指向已安装的 `BackdropCraft.exe`，确认 `BackdropCraft.Window.exe` 进程出现且显示工作台。旧版本运行时安装器只安装，等用户完成旧任务并正常退出后再打开快捷方式。请勿强制结束任务。窗口首次加载可能需要等待。不要输出或分享一次性登录链接。
5. 如果已有模型可用，告知用户已就绪。否则请用户在窗口内选快速或高清模式，阅读说明并确认「下载并启用」。不要代用户接受实验模型说明。只有模型已就绪才能说已可处理图片。
6. 简洁告知安装位置、今后双击「BackdropCraft」即可打开，以及模型是否还需要用户确认。升级时按相同步骤安装。历史、模型与设置位于 `%LOCALAPPDATA%\BackdropCraft`，勿删除。
