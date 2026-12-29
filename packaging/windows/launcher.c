/* TankerWatch.exe: starts the bundled Python with app.py, without a console window, and uninstalls with --uninstall.
 * Keys, settings, data and the log live in %LOCALAPPDATA%\TankerWatch, so updates and uninstalling never touch them. */
#ifndef UNICODE
#define UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <shlobj.h>
#include <stdio.h>
static wchar_t dir[MAX_PATH], user[MAX_PATH];
static int say(const wchar_t *m, UINT f){return MessageBoxW(0,m,L"TankerWatch",f|MB_SETFOREGROUND);}
static BOOL webview2(void){static const wchar_t *K=L"\\EdgeUpdate\\Clients\\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";wchar_t p[200],v[80];HKEY R[]={HKEY_CURRENT_USER,HKEY_LOCAL_MACHINE,HKEY_LOCAL_MACHINE};const wchar_t *S[]={L"Software\\Microsoft",L"SOFTWARE\\WOW6432Node\\Microsoft",L"SOFTWARE\\Microsoft"};
  for(int i=0;i<3;i++){DWORD n=sizeof v;_snwprintf(p,199,L"%ls%ls",S[i],K);if(!RegGetValueW(R[i],p,L"pv",RRF_RT_REG_SZ,0,v,&n)&&v[0]&&wcscmp(v,L"0.0.0.0"))return TRUE;}return FALSE;}
static BOOL start(const wchar_t *extra,PROCESS_INFORMATION *pi,HANDLE job){wchar_t cmd[1200],log[MAX_PATH+40];
  _snwprintf(log,MAX_PATH+39,L"%ls\\tankerwatch.log",user);SECURITY_ATTRIBUTES sa={sizeof sa,0,TRUE};HANDLE f=CreateFileW(log,GENERIC_WRITE,FILE_SHARE_READ,&sa,CREATE_ALWAYS,0,0);HANDLE nul=CreateFileW(L"NUL",GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,&sa,OPEN_EXISTING,0,0);
  STARTUPINFOW si={0};si.cb=sizeof si;si.dwFlags=STARTF_USESTDHANDLES;si.hStdInput=nul;si.hStdOutput=si.hStdError=f;
  _snwprintf(cmd,1199,L"\"%ls\\python\\python.exe\" -s \"%ls\\app\\app.py\"%ls",dir,dir,extra);cmd[1199]=0;
  BOOL ok=CreateProcessW(0,cmd,0,0,TRUE,CREATE_NO_WINDOW|CREATE_SUSPENDED,0,dir,&si,pi);if(f!=INVALID_HANDLE_VALUE)CloseHandle(f);CloseHandle(nul);if(!ok)return FALSE;AssignProcessToJobObject(job,pi->hProcess);ResumeThread(pi->hThread);return TRUE;}
static BOOL wipe(const wchar_t *d){wchar_t p[1024];WIN32_FIND_DATAW f;_snwprintf(p,1023,L"%ls\\*",d);p[1023]=0;HANDLE h=FindFirstFileW(p,&f);if(h==INVALID_HANDLE_VALUE)return GetFileAttributesW(d)==INVALID_FILE_ATTRIBUTES;BOOL ok=TRUE;
  do{if(!wcscmp(f.cFileName,L".")||!wcscmp(f.cFileName,L".."))continue;_snwprintf(p,1023,L"%ls\\%ls",d,f.cFileName);p[1023]=0;if(f.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)ok=((f.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT)?RemoveDirectoryW(p):wipe(p))&&ok;else{SetFileAttributesW(p,FILE_ATTRIBUTE_NORMAL);ok=DeleteFileW(p)&&ok;}}while(FindNextFileW(h,&f));FindClose(h);return RemoveDirectoryW(d)&&ok;}
static void unlinkAt(int c){wchar_t p[MAX_PATH];if(!SHGetFolderPathW(0,c,0,0,p)){wcsncat(p,L"\\TankerWatch.lnk",MAX_PATH-wcslen(p)-1);DeleteFileW(p);}}
/* The running exe cannot delete itself: --uninstall copies it to the temp folder, and that copy does the work. */
static int uninstall(BOOL copy){wchar_t t[MAX_PATH],me[MAX_PATH],args[40]=L"--uninstall-now";
  if(!copy){if(say(L"Remove TankerWatch from this computer?\n\nYour keys, settings and data are kept.",MB_YESNO|MB_ICONQUESTION)!=IDYES)return 0;
    GetTempPathW(MAX_PATH,t);wcsncat(t,L"TankerWatch-uninstall.exe",MAX_PATH-wcslen(t)-1);GetModuleFileNameW(0,me,MAX_PATH);if(!CopyFileW(me,t,FALSE)||(INT_PTR)ShellExecuteW(0,L"open",t,args,0,SW_SHOWNORMAL)<=32){say(L"TankerWatch could not be removed.",MB_ICONERROR);return 1;}return 0;}
  Sleep(1500);SetCurrentDirectoryW(L"C:\\");_snwprintf(t,MAX_PATH-1,L"%ls\\TankerWatch.exe",dir);if(GetFileAttributesW(t)==INVALID_FILE_ATTRIBUTES)return 0;
  if(!DeleteFileW(t)){say(L"TankerWatch is open. Close it and try again.",MB_ICONWARNING);return 1;}
  BOOL ok=wipe(dir);unlinkAt(CSIDL_PROGRAMS);unlinkAt(CSIDL_DESKTOPDIRECTORY);RegDeleteKeyW(HKEY_CURRENT_USER,L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\TankerWatch");
  wchar_t m[700];_snwprintf(m,699,L"TankerWatch is removed.%ls\n\nYour keys and data are still in:\n%ls\nDelete that folder too if you do not want them.",ok?L"":L" A few files were in use and stayed behind.",user);say(m,MB_ICONINFORMATION);return 0;}
int WINAPI wWinMain(HINSTANCE a,HINSTANCE b,PWSTR c,int s){(void)a;(void)b;(void)s;
  if(SHGetFolderPathW(0,CSIDL_LOCAL_APPDATA|CSIDL_FLAG_CREATE,0,0,user))return 1;wcscpy(dir,user);wcsncat(dir,L"\\Programs\\TankerWatch",MAX_PATH-wcslen(dir)-1);wcsncat(user,L"\\TankerWatch",MAX_PATH-wcslen(user)-1);
  if(!wcscmp(c,L"--uninstall"))return uninstall(FALSE);if(!wcscmp(c,L"--uninstall-now"))return uninstall(TRUE);
  CreateDirectoryW(user,0);wchar_t v[MAX_PATH+20];_snwprintf(v,MAX_PATH+19,L"%ls\\config.yaml",user);SetEnvironmentVariableW(L"TW_CONFIG",v);_snwprintf(v,MAX_PATH+19,L"%ls\\data",user);SetEnvironmentVariableW(L"TW_APP__DATA_DIR",v);
  SetEnvironmentVariableW(L"PYTHONUTF8",L"1");SetEnvironmentVariableW(L"PYTHONUNBUFFERED",L"1");SetEnvironmentVariableW(L"PYTHONHOME",0);SetEnvironmentVariableW(L"PYTHONPATH",0);
  HANDLE one=CreateMutexW(0,FALSE,L"Local\\TankerWatchApp");if(GetLastError()==ERROR_ALREADY_EXISTS){say(L"TankerWatch is already open, or still starting. The first start can take a minute.",MB_ICONINFORMATION);return 0;}
  HANDLE job=CreateJobObjectW(0,0);JOBOBJECT_EXTENDED_LIMIT_INFORMATION li={0};li.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;SetInformationJobObject(job,JobObjectExtendedLimitInformation,&li,sizeof li);
  PROCESS_INFORMATION pi;DWORD rc=1;BOOL window=webview2()&&wcscmp(c,L"--no-window");
  if(window){if(!start(L"",&pi,job)){say(L"TankerWatch could not start. Please install it again.",MB_ICONERROR);return 1;}WaitForSingleObject(pi.hProcess,INFINITE);GetExitCodeProcess(pi.hProcess,&rc);if(!rc)return 0;}
  if(!window||rc!=2){ /* no built-in browser on this PC, or the window failed: use the normal browser */
    if(!start(L" --no-window",&pi,job)){say(L"TankerWatch could not start. Please install it again.",MB_ICONERROR);return 1;}
    if(WaitForSingleObject(pi.hProcess,20000)==WAIT_TIMEOUT){say(L"TankerWatch is opening in your web browser.\n\nLeave this box open while you use it. Press OK to close TankerWatch.",MB_ICONINFORMATION);TerminateJobObject(job,0);return 0;}GetExitCodeProcess(pi.hProcess,&rc);}
  wchar_t m[700];if(rc==2)_snwprintf(m,699,L"Another program is using the spot TankerWatch needs. Close any other TankerWatch, or restart the computer, then try again.");else _snwprintf(m,699,L"TankerWatch stopped with a problem. The details are in:\n%ls\\tankerwatch.log",user);say(m,MB_ICONERROR);CloseHandle(one);return 1;}
