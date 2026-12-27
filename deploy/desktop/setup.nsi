Unicode true
Name "ZenPOS Desktop"
OutFile "ZenPOS-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\ZenPOS Desktop"
RequestExecutionLevel user
SetCompressor zlib
CRCCheck force
ShowInstDetails show
!include "x64.nsh"
!include "WinVer.nsh"
!include "FileFunc.nsh"
Var Stage
Var Previous
Var Parent
Var Result
Var SwapFrom
Var SwapTo
Var SwapOperation
Var SwapError
Var SwapAttempts
Var SwapResult
Var SwapMessage
Var BackupMade
Var FailureOperation
Var FailureError
Var InstallerMutex
!include "MUI2.nsh"
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "ZenPOS is ready"
!define MUI_FINISHPAGE_TEXT "Open ZenPOS from your desktop or search for ZenPOS in Start.$\r$\n$\r$\nFor first-time setup, open ZenPOS > Operator console and choose 1."
!define MUI_FINISHPAGE_RUN "$INSTDIR\ZenPOS.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Launch ZenPOS now"
!define MUI_FINISHPAGE_SHOWREADME
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Start ZenPOS when I sign in to Windows"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION EnableLogin
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_LANGUAGE "English"

Function EnableLogin
  SetOutPath "$INSTDIR"
  ClearErrors
  CreateShortcut "$SMSTARTUP\ZenPOS Desktop.lnk" "$INSTDIR\ZenPOS.exe"
  IfErrors 0 +2
  MessageBox MB_OK|MB_ICONEXCLAMATION "Windows could not enable launch at sign-in. Use ZenPOS Desktop in Start." /SD IDOK
FunctionEnd

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "ZenPOS Desktop requires 64-bit Windows on an x64 PC." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_OK|MB_ICONSTOP "ZenPOS Desktop requires Windows 10 or 11 (64-bit)." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  # Prevent two installers in the same session from swapping folders at once.
  # The OS releases the handle when the installer exits.
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\ZenPOS-Desktop-Installer") p .r0 ?e'
  Pop $1
  StrCpy $InstallerMutex $0
  StrCmp $0 "0" mutex_failed
  StrCmp $1 "183" mutex_failed mutex_ready
  mutex_failed:
    MessageBox MB_OK|MB_ICONSTOP "Another ZenPOS setup may already be running. Close it before retrying." /SD IDOK
    SetErrorLevel 1
    Abort
  mutex_ready:
FunctionEnd

Function LogSwap
  DetailPrint "$SwapMessage"
  ClearErrors
  FileOpen $1 "$TEMP\ZenPOS-Setup-swap.log" a
  IfErrors log_done
  FileSeek $1 0 END
  FileWrite $1 "$SwapMessage$\r$\n"
  FileClose $1
  log_done:
FunctionEnd

Function MoveProgramFolder
  # Directory moves are same-volume, non-overwriting operations. Do not
  # schedule moves for reboot or force-delete files held by other processes.
  StrCpy $SwapAttempts 0
  StrCpy $SwapResult "failed"
  move_retry:
    IntOp $SwapAttempts $SwapAttempts + 1
    System::Call 'kernel32::MoveFileExW(w "$SwapFrom", w "$SwapTo", i 0) i .r0 ?e'
    Pop $SwapError
    StrCmp $0 "1" move_success move_error
  move_error:
    StrCpy $SwapMessage "$SwapOperation failed: Win32 error $SwapError (attempt $SwapAttempts). From=$SwapFrom To=$SwapTo"
    Call LogSwap
    IntCmp $SwapAttempts 45 move_end possible_retry move_end
  possible_retry:
    # ACCESS_DENIED, SHARING_VIOLATION, LOCK_VIOLATION, USER_MAPPED_FILE.
    # Defender, Explorer or a recently stopped application can briefly
    # hold a directory/file handle. Permanent failures remain fail-closed.
    StrCmp $SwapError "5" wait_retry
    StrCmp $SwapError "32" wait_retry
    StrCmp $SwapError "33" wait_retry
    StrCmp $SwapError "1224" wait_retry move_end
  wait_retry:
    Sleep 1000
    Goto move_retry
  move_success:
    StrCpy $SwapResult "ok"
    StrCpy $SwapMessage "$SwapOperation succeeded (attempt $SwapAttempts). From=$SwapFrom To=$SwapTo"
    Call LogSwap
  move_end:
FunctionEnd

Section
  # Install into a unique sibling directory. Existing files remain untouched
  # until the packaged runtime has verified every byte and native dependency.
  ${GetParent} "$INSTDIR" $Parent
  ClearErrors
  CreateDirectory "$Parent"
  GetTempFileName $Stage "$Parent"
  IfErrors stage_failed
  Delete "$Stage"
  StrCpy $Previous "$Stage.previous"
  StrCpy $BackupMade "0"
  SetOutPath "$Stage"
  ClearErrors
  FileOpen $1 "$TEMP\ZenPOS-Setup-swap.log" w
  IfErrors start_extract
  FileWrite $1 "Stage=$Stage$\r$\nTarget=$INSTDIR$\r$\nPrevious=$Previous$\r$\n"
  FileClose $1
  start_extract:
  SetOverwrite on
  ClearErrors
  File /r "bundle\*"
  IfErrors extraction_failed
  # Avoid inheriting the staged program folder as any verifier process's
  # working directory. Windows locks a process's current directory.
  SetOutPath "$Parent"
  DetailPrint "Verifying installation and native runtime. Please wait..."
  nsExec::ExecToLog /TIMEOUT=180000 '"$Stage\resources\runtime\python.exe" -I -B "$Stage\verify_bundle.py" install-check "$Stage" --target "$INSTDIR"'
  Pop $Result
  StrCmp $Result "0" 0 verification_failed
  ClearErrors
  WriteUninstaller "$Stage\Uninstall-ZenPOS.exe"
  IfErrors extraction_failed
  # Repeat the active-process check immediately before the directory swap.
  nsExec::ExecToLog /TIMEOUT=180000 '"$Stage\resources\runtime\python.exe" -I -B "$Stage\verify_bundle.py" target-check "$Stage" --target "$INSTDIR"'
  Pop $Result
  StrCmp $Result "0" 0 verification_failed
  SetOutPath "$Parent"
  IfFileExists "$INSTDIR\." backup_existing install_new
  backup_existing:
    StrCpy $SwapOperation "Backup existing program"
    StrCpy $SwapFrom "$INSTDIR"
    StrCpy $SwapTo "$Previous"
    Call MoveProgramFolder
    StrCmp $SwapResult "ok" backup_made backup_failed
  backup_made:
    StrCpy $BackupMade "1"
  install_new:
    StrCpy $SwapOperation "Promote staged program"
    StrCpy $SwapFrom "$Stage"
    StrCpy $SwapTo "$INSTDIR"
    Call MoveProgramFolder
    StrCmp $SwapResult "ok" installed promotion_failed
  backup_failed:
    StrCpy $FailureOperation "$SwapOperation"
    StrCpy $FailureError "$SwapError"
    Goto replacement_failed
  promotion_failed:
    StrCpy $FailureOperation "$SwapOperation"
    StrCpy $FailureError "$SwapError"
    StrCmp $BackupMade "1" rollback replacement_failed
  rollback:
    StrCpy $SwapOperation "Restore previous program"
    StrCpy $SwapFrom "$Previous"
    StrCpy $SwapTo "$INSTDIR"
    Call MoveProgramFolder
    StrCmp $SwapResult "ok" replacement_failed rollback_failed
  rollback_failed:
    MessageBox MB_OK|MB_ICONSTOP "$FailureOperation failed (Windows error $FailureError). Restoring previous files also failed (Windows error $SwapError). Both folders are retained: $Previous and $Stage. Business data is untouched. Contact support with %TEMP%\ZenPOS-Setup-swap.log." /SD IDOK
    Goto failed_keep_stage
  installed:
    SetOutPath "$INSTDIR"
    ClearErrors
    CreateDirectory "$SMPROGRAMS\ZenPOS"
    CreateShortcut "$SMPROGRAMS\ZenPOS\ZenPOS Desktop.lnk" "$INSTDIR\ZenPOS.exe"
    CreateShortcut "$SMPROGRAMS\ZenPOS\ZenPOS Operator.lnk" "$INSTDIR\Operator-ZenPOS.bat"
    CreateShortcut "$DESKTOP\ZenPOS Desktop.lnk" "$INSTDIR\ZenPOS.exe"
    IfErrors 0 +2
    MessageBox MB_OK|MB_ICONEXCLAMATION "Windows could not create every shortcut. Use Launch ZenPOS now or open $INSTDIR\ZenPOS.exe." /SD IDOK
    IfFileExists "$SMSTARTUP\ZenPOS Desktop.lnk" 0 +2
    Call EnableLogin
    StrCmp $BackupMade "1" 0 done
    DetailPrint "Previous program files retained at $Previous (business data is separate)."
    Goto done
  stage_failed:
    MessageBox MB_OK|MB_ICONSTOP "Could not create the installation staging folder. Check free space and permissions." /SD IDOK
    SetErrorLevel 1
    Abort
  extraction_failed:
    MessageBox MB_OK|MB_ICONSTOP "ZenPOS could not extract all program files. Check available disk space and the installer checksum. Business data has not been removed." /SD IDOK
    Goto failed
  verification_failed:
    MessageBox MB_OK|MB_ICONSTOP "ZenPOS could not verify program files, Windows compatibility or native dependencies, or ZenPOS is still running. PostgreSQL requires ASCII-only program and Windows profile paths (spaces allowed). See installer details or %TEMP%\ZenPOS-Setup-check.log. Your previous installation and business data have not been replaced." /SD IDOK
    Goto failed
  replacement_failed:
    MessageBox MB_OK|MB_ICONSTOP "$FailureOperation failed (Windows error $FailureError). Restart Windows and retry from your Downloads folder after closing ZenPOS and its operator console. Business data is untouched. Send %TEMP%\ZenPOS-Setup-swap.log to support if this repeats." /SD IDOK
    Goto failed
  failed:
    SetOutPath "$Parent"
    RMDir /r "$Stage"
  failed_keep_stage:
    SetErrorLevel 1
    Abort
  done:
    SetOutPath "$INSTDIR"
SectionEnd

Section "Uninstall"
  MessageBox MB_OKCANCEL "Close ZenPOS Desktop first. Application files will be removed; your database, keys and backups remain in LocalAppData." IDCANCEL cancel
  Delete "$SMSTARTUP\ZenPOS Desktop.lnk"
  Delete "$DESKTOP\ZenPOS Desktop.lnk"
  Delete "$SMPROGRAMS\ZenPOS\ZenPOS Desktop.lnk"
  Delete "$SMPROGRAMS\ZenPOS\ZenPOS Operator.lnk"
  RMDir "$SMPROGRAMS\ZenPOS"
  RMDir /r "$INSTDIR"
  cancel:
SectionEnd
