' github-accelerator 补件：以管理员身份运行 apply-hosts.ps1（触发 UAC 弹窗）
' 用法（Git Bash）：wscript.exe //nologo elevate-and-run.vbs
Set sh = CreateObject("Shell.Application")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
ps1 = here & "\apply-hosts.ps1"
sh.ShellExecute "powershell.exe", "-NoProfile -ExecutionPolicy Bypass -File """ & ps1 & """", "", "runas", 1
