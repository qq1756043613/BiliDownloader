Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
launchFull = fso.BuildPath(baseDir, "start.bat")
desktopDir = shell.SpecialFolders("Desktop")
lnkPath = fso.BuildPath(desktopDir, "BiliDownloader.lnk")

Set shortcut = shell.CreateShortcut(lnkPath)
shortcut.TargetPath = launchFull
shortcut.WorkingDirectory = baseDir
shortcut.Description = "BiliDownloader"
shortcut.Save

MsgBox ChrW(&H5DF2) & ChrW(&H5728) & ChrW(&H684C) & ChrW(&H9762) & ChrW(&H521B) & ChrW(&H5EFA) & " BiliDownloader " & ChrW(&H5FEB) & ChrW(&H6377) & ChrW(&H65B9) & ChrW(&H5F0F) & ChrW(&HFF01), vbInformation, "BiliDownloader"
