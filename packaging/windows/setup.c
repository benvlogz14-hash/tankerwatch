/* TankerWatch Setup: an early-2000s-style installer. The progress bar is a sea and a small tanker sails along it.
 *
 * Installs for the current user only (no administrator rights):
 *   %LOCALAPPDATA%\Programs\TankerWatch   the program, with its own copy of Python
 *   %LOCALAPPDATA%\TankerWatch            the person's keys, settings and data (never touched here)
 * plus Start menu and optional desktop shortcuts and an entry under Settings > Apps. It does not go online.
 * The payload is one gzip stream (resource 100) of records: u16 path length, UTF-8 path, u32 size, bytes.
 */
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <shlobj.h>
#include <math.h>
#include <stdio.h>
#include <zlib.h>
#define CW 620
#define CH 420
#define FX 4   /* our own blue window frame: left/right/bottom */
#define FY 30  /* and its title bar */
enum { B_NEXT = 10, B_BACK, B_CANCEL, E_KEY, C_DESK, C_RUN };
enum { P_HELLO, P_KEY, P_WHERE, P_COPY, P_DONE, P_FAIL };
#define WM_COPIED (WM_APP+1)
static HWND win, bNext, bBack, bCancel, eKey, cDesk, cRun; static HFONT fT, fN, fM, fC, fH;
static int page, frame; static volatile LONG prog; static volatile LONG done1000, stop; static wchar_t dir[MAX_PATH], now[300], fail[500];
static const char *SHIP[16] = {"................","..........ww....","..........ww....",".........wwww...",".........wdww...",".........wwww...",".kk..kk..wwww...",".kk..kk..wwww...","kkkkkkkkkkkkkkk.","rrrrrrrrrrrrrrr.","rrrrrrrrrrrrrrr.",".rrrrrrrrrrrrr..","..rrrrrrrrrrr...","...kkkkkkkkk....","................","................"};
static void box(HDC d,int x,int y,int w,int h,COLORREF c){RECT r={x,y,x+w,y+h};SetBkColor(d,c);ExtTextOutA(d,0,0,ETO_OPAQUE,&r,"",0,0);}
static void ship(HDC d,int x,int y,int s){for(int j=0;j<16;j++)for(int i=0;i<16;i++){char c=SHIP[j][i];if(c=='.')continue;box(d,x+i*s,y+j*s,s,s,c=='k'?RGB(0,0,0):c=='w'?RGB(255,255,255):c=='d'?RGB(128,128,128):RGB(192,0,0));}
  for(int k=0;k<3;k++){int t=(frame/3+k*7)%21;box(d,x+(2-t/5)*s,y+(5-t/3)*s,s,s,RGB(128,128,128));}}
static void txt(HDC d,HFONT f,COLORREF c,int x,int y,int w,int h,const char*s){RECT r={x,y,x+w,y+h};SelectObject(d,f);SetTextColor(d,c);SetBkMode(d,TRANSPARENT);DrawTextA(d,s,-1,&r,DT_WORDBREAK|DT_NOPREFIX);}
static void edge(HDC d,int x,int y,int w,int h,UINT e){RECT r={x,y,x+w,y+h};DrawEdge(d,&r,e,BF_RECT);}
static int wave(int x,int amp){return (int)floor(sin((x+frame*2)/14.0)*amp+sin((x-frame)/7.0)*amp*.5);}
/* water from sea level down, in 4 px blocks so it stays chunky */
static void sea(HDC d,int x0,int y0,int w,int bottom,int amp){for(int x=0;x<w;x+=4){int bw=w-x<4?w-x:4,y=y0+wave(x/4*4,amp)/2*2;
  box(d,x0+x,y,bw,4,RGB(255,255,255));box(d,x0+x,y+4,bw,8,RGB(16,132,208));if(bottom>y+12)box(d,x0+x,y+12,bw,bottom-y-12,((x/4+frame/8)%9)?RGB(0,0,160):RGB(0,40,190));}}
static void scene(HDC d){ /* left picture panel */
  static const COLORREF S[]={RGB(0,0,96),RGB(64,0,112),RGB(128,0,112),RGB(192,32,64),RGB(240,112,32),RGB(255,176,0)};
  for(int i=0;i<6;i++)box(d,12,12+i*36,164,36,S[i]);
  for(int j=-7;j<8;j++){int r=(int)(sqrt(64-j*j)*4);box(d,94-r,186+j*4,r*2,4,RGB(255,232,96));}
  for(int i=0;i<14;i++)if((frame/12+i)%5)box(d,18+(i*61)%150,18+(i*37)%70,2,2,RGB(255,255,255));
  int b=wave(60,3)/2*2; ship(d,40,156+b,7); sea(d,12,236,164,368,4);}
static void bar(HDC d){int x=24,y=150,w=572,h=96;box(d,x,y,w,h,RGB(255,255,255));HRGN r=CreateRectRgn(x+2+FX,y+2+FY,x+w-2+FX,y+h-2+FY); /* clip regions ignore the viewport origin */SelectClipRgn(d,r);
  int f=(w-4)*prog/1000; if(f>0)sea(d,x+2,y+60,f,y+h,3);
  int sx=x+2+f-44; if(sx<x+4)sx=x+4; if(sx>x+w-52)sx=x+w-52; ship(d,sx,y+22+wave(f,3)/2*2,3);
  SelectClipRgn(d,0);DeleteObject(r);edge(d,x,y,w,h,EDGE_SUNKEN);}

static BOOL mkdirs(wchar_t *path){ /* make every folder above the file in path */
  for(wchar_t *p=path+3;*p;p++)if(*p==L'\\'){*p=0;BOOL ok=CreateDirectoryW(path,0)||GetLastError()==ERROR_ALREADY_EXISTS;*p=L'\\';if(!ok)return FALSE;}return TRUE;}
static BOOL wipe(const wchar_t *d){ /* delete a folder tree; links are removed, never followed */
  wchar_t p[1024];WIN32_FIND_DATAW f;_snwprintf(p,1023,L"%ls\\*",d);p[1023]=0;HANDLE h=FindFirstFileW(p,&f);if(h==INVALID_HANDLE_VALUE)return GetFileAttributesW(d)==INVALID_FILE_ATTRIBUTES;
  BOOL ok=TRUE;do{if(!wcscmp(f.cFileName,L".")||!wcscmp(f.cFileName,L".."))continue;_snwprintf(p,1023,L"%ls\\%ls",d,f.cFileName);p[1023]=0;
    if(f.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)ok=((f.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT)?RemoveDirectoryW(p):wipe(p))&&ok;else{SetFileAttributesW(p,FILE_ATTRIBUTE_NORMAL);ok=DeleteFileW(p)&&ok;}}while(FindNextFileW(h,&f));
  FindClose(h);return RemoveDirectoryW(d)&&ok;}
static BOOL shortcut(int csidl,const wchar_t *file,const wchar_t *target,const wchar_t *args){wchar_t p[MAX_PATH];IShellLinkW *l=0;IPersistFile *f=0;BOOL ok=FALSE;
  if(SHGetFolderPathW(0,csidl|CSIDL_FLAG_CREATE,0,0,p))return FALSE;wcsncat(p,file,MAX_PATH-wcslen(p)-1);
  if(SUCCEEDED(CoCreateInstance(&CLSID_ShellLink,0,CLSCTX_INPROC_SERVER,&IID_IShellLinkW,(void**)&l))){l->lpVtbl->SetPath(l,target);l->lpVtbl->SetArguments(l,args);l->lpVtbl->SetWorkingDirectory(l,dir);l->lpVtbl->SetDescription(l,L"TankerWatch");
    if(SUCCEEDED(l->lpVtbl->QueryInterface(l,&IID_IPersistFile,(void**)&f))){ok=SUCCEEDED(f->lpVtbl->Save(f,p,TRUE));f->lpVtbl->Release(f);}l->lpVtbl->Release(l);}return ok;}
static void reg(HKEY k,const wchar_t *n,const wchar_t *v){RegSetValueExW(k,n,0,REG_SZ,(const BYTE*)v,(DWORD)(wcslen(v)+1)*2);}
static z_stream z; static unsigned char out[1<<16]; static DWORD inTotal;
static BOOL need(void *to,DWORD n){unsigned char *t=to;while(n){z.next_out=t;z.avail_out=n;int r=inflate(&z,Z_NO_FLUSH);DWORD got=n-z.avail_out;t+=got;n-=got;if(r==Z_STREAM_END)return n==0;if(r!=Z_OK)return FALSE;}return TRUE;}
static DWORD bad(const wchar_t *m){wcsncpy(fail,m,499);PostMessageW(win,WM_COPIED,0,0);return 1;}
static BOOL desk;
static DWORD WINAPI copier(void *x){(void)x;CoInitialize(0);wchar_t p[1024],w[600];char u[600];
  wcscpy(now,L"Making room...");
  static const wchar_t *OLD[]={L"\\python",L"\\app"};
  _snwprintf(p,1023,L"%ls\\TankerWatch.exe",dir);if(GetFileAttributesW(p)!=INVALID_FILE_ATTRIBUTES&&!DeleteFileW(p))return bad(L"TankerWatch is open. Close it, then run this setup again.");
  for(int i=0;i<2;i++){_snwprintf(p,1023,L"%ls%ls",dir,OLD[i]);if(GetFileAttributesW(p)!=INVALID_FILE_ATTRIBUTES&&!wipe(p))return bad(L"The old copy could not be replaced. Close TankerWatch, then run this setup again.");}
  HRSRC r=FindResourceW(0,MAKEINTRESOURCEW(100),RT_RCDATA);if(!r)return bad(L"This setup file is damaged. Please download it again.");
  z.next_in=LockResource(LoadResource(0,r));z.avail_in=inTotal=SizeofResource(0,r);if(inflateInit2(&z,31)!=Z_OK)return bad(L"Not enough memory.");
  for(;;){unsigned short n;DWORD size;if(!need(&n,2)||n>=600)return bad(L"This setup file is damaged. Please download it again.");if(!n)break;
    if(!need(u,n)||!need(&size,4))return bad(L"This setup file is damaged. Please download it again.");u[n]=0;MultiByteToWideChar(CP_UTF8,0,u,-1,w,600);
    if(wcsstr(w,L"..")||w[0]==L'\\')return bad(L"This setup file is damaged. Please download it again.");
    _snwprintf(p,1023,L"%ls\\%ls",dir,w);p[1023]=0;_snwprintf(now,299,L"Copying %ls",w);
    if(!mkdirs(p))return bad(L"A folder could not be made. Check that your disk is not full.");
    HANDLE f=CreateFileW(p,GENERIC_WRITE,0,0,CREATE_ALWAYS,0,0);if(f==INVALID_HANDLE_VALUE)return bad(L"A file could not be written. Close TankerWatch if it is open, and check that your disk is not full.");
    while(size){DWORD k=size<sizeof out?size:sizeof out,wr;while(!stop&&done1000>prog+10)Sleep(5); /* let the ship keep up: a crossing takes about 15 seconds */
      if(stop){CloseHandle(f);return bad(L"You stopped the setup. TankerWatch is not installed.");}
      if(!need(out,k)){CloseHandle(f);return bad(L"This setup file is damaged. Please download it again.");}if(!WriteFile(f,out,k,&wr,0)||wr!=k){CloseHandle(f);return bad(L"A file could not be written. Your disk may be full.");}size-=k;
      done1000=(LONG)(980.0*(inTotal-z.avail_in)/inTotal);}CloseHandle(f);}
  { int e;do{z.next_out=out;z.avail_out=sizeof out;e=inflate(&z,Z_FINISH);}while(e==Z_OK);if(e!=Z_STREAM_END)return bad(L"This setup file is damaged. Please download it again."); } /* checks the CRC */
  wcscpy(now,L"Adding TankerWatch to the Start menu");
  wchar_t exe[1024];_snwprintf(exe,1023,L"%ls\\TankerWatch.exe",dir);shortcut(CSIDL_PROGRAMS,L"\\TankerWatch.lnk",exe,L"");if(desk)shortcut(CSIDL_DESKTOPDIRECTORY,L"\\TankerWatch.lnk",exe,L"");
  HKEY k;if(!RegCreateKeyExW(HKEY_CURRENT_USER,L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\TankerWatch",0,0,0,KEY_WRITE,0,&k,0)){reg(k,L"DisplayName",L"TankerWatch");reg(k,L"DisplayIcon",exe);reg(k,L"InstallLocation",dir);reg(k,L"DisplayVersion",L"" VER);reg(k,L"Publisher",L"TankerWatch");
    _snwprintf(p,1023,L"\"%ls\" --uninstall",exe);reg(k,L"UninstallString",p);DWORD one=1;RegSetValueExW(k,L"NoModify",0,REG_DWORD,(BYTE*)&one,4);RegSetValueExW(k,L"NoRepair",0,REG_DWORD,(BYTE*)&one,4);RegCloseKey(k);}
  done1000=1000;PostMessageW(win,WM_COPIED,1,0);return 0;}
static void txtw(HDC d,HFONT f,COLORREF c,int x,int y,int w,int h,const wchar_t*s,UINT e){RECT r={x,y,x+w,y+h};SelectObject(d,f);SetTextColor(d,c);SetBkMode(d,TRANSPARENT);DrawTextW(d,s,-1,&r,e|DT_NOPREFIX);}
static void frameit(HDC d){ /* blue title bar and outline, rounded at the top */
  static const COLORREF C[]={RGB(0,60,200),RGB(90,150,255),RGB(50,120,250),RGB(20,95,235),RGB(0,85,225),RGB(0,85,225),RGB(0,90,232),RGB(0,95,240),RGB(0,100,248),RGB(0,72,205)};
  box(d,0,0,CW+2*FX,CH+FY+FX,RGB(0,72,205));for(int y=0;y<FY;y++)box(d,0,y,CW+2*FX,1,C[y<4?y:y<26?4+(y-4)/6:9]);
  box(d,1,FY,1,CH+FX-1,RGB(60,130,250));box(d,CW+2*FX-2,FY,1,CH+FX-1,RGB(0,50,160));
  ship(d,8,7,1);txt(d,fC,RGB(0,30,110),31,6,400,24,"TankerWatch Setup");txt(d,fC,RGB(255,255,255),30,5,400,24,"TankerWatch Setup");
  int x=CW+2*FX-27;box(d,x,5,21,21,RGB(255,255,255));box(d,x+1,6,19,19,RGB(200,60,30));box(d,x+1,6,19,8,RGB(230,110,80));for(int i=0;i<9;i++){box(d,x+6+i,11+i,2,1,RGB(255,255,255));box(d,x+14-i,11+i,2,1,RGB(255,255,255));}}
static void head(HDC d,const char *t,const char *sub){box(d,0,0,CW,62,RGB(255,255,255));txt(d,fH,RGB(0,0,0),20,10,480,22,t);txt(d,fN,RGB(0,0,0),36,32,480,24,sub);ship(d,CW-60,7,3);edge(d,0,62,CW,2,EDGE_ETCHED);}
static void paint(HDC d){char b[80];COLORREF K=RGB(0,0,0);frameit(d);SetViewportOrgEx(d,FX,FY,0);box(d,0,0,CW,CH,RGB(236,233,216));
  if(page==P_HELLO||page>=P_DONE){box(d,0,0,CW,356,RGB(255,255,255));SetViewportOrgEx(d,FX-12,FY-12,0);HRGN g=CreateRectRgn(FX,FY,FX+164,FY+356);SelectClipRgn(d,g);scene(d);SelectClipRgn(d,0);DeleteObject(g);SetViewportOrgEx(d,FX,FY,0);}
  edge(d,0,356,CW,2,EDGE_ETCHED);
  if(page==P_HELLO){txt(d,fT,K,184,18,420,80,"Welcome to TankerWatch,\nwhere we make money.");
    txt(d,fN,K,184,104,416,240,"This will install TankerWatch on your computer. You do not need to install anything else.\n\nTankerWatch starts with made-up ships and pretend money, so you can press anything.\n\nPlease close TankerWatch if it is already open.\n\nClick Next to continue, or Cancel to exit Setup.");}
  if(page==P_KEY){head(d,"Product Key","Please enter your product key.");txt(d,fN,K,24,84,572,40,"You will find it on the back of the box, under the seagull. No box? Ours is filled in for you.");
    txt(d,fN,RGB(70,70,70),24,196,572,60,"This part is just for fun. TankerWatch is free and any key works.");}
  if(page==P_WHERE){head(d,"Ready to Install","Setup is ready to put TankerWatch on your computer.");txt(d,fN,K,24,84,572,24,"Destination folder:");box(d,24,108,572,30,RGB(255,255,255));edge(d,24,108,572,30,EDGE_SUNKEN);txtw(d,fN,K,32,114,556,22,dir,DT_SINGLELINE|DT_PATH_ELLIPSIS);
    txt(d,fN,K,24,200,572,80,"If you had TankerWatch before, your keys and settings are kept.\n\nClick Install to begin.");}
  if(page==P_COPY){head(d,"Installing","Please wait while the ship crosses the ocean.");
    txt(d,fN,K,24,84,572,24,"Status:");txtw(d,fN,K,24,112,572,24,now,DT_SINGLELINE|DT_PATH_ELLIPSIS);bar(d);sprintf(b,"%d%% of the way across",(int)(prog/10));txt(d,fN,K,24,256,400,26,b);}
  if(page==P_DONE){txt(d,fT,K,184,18,420,40,"Land ahoy!");txt(d,fN,K,184,76,416,170,"TankerWatch is installed.\n\nFrom now on, open it from the Start menu or the ship on your desktop.\n\nThe first start can take a minute.");}
  if(page==P_FAIL){txt(d,fT,RGB(160,0,0),184,18,420,40,"The ship did not arrive");txtw(d,fN,K,184,76,416,200,fail,DT_WORDBREAK);}
  SetViewportOrgEx(d,0,0,0);}
static void on(HWND h,int v){ShowWindow(h,v?SW_SHOW:SW_HIDE);}
static void go(int p){page=p;int end=p>=P_DONE;on(eKey,p==P_KEY);on(cDesk,p==P_WHERE);on(cRun,p==P_DONE);on(bBack,!end);on(bCancel,!end);EnableWindow(bBack,p==P_KEY||p==P_WHERE);EnableWindow(bNext,p!=P_COPY);SetWindowTextW(bNext,p==P_DONE?L"Finish":p==P_FAIL?L"Close":p==P_WHERE?L"Install":L"Next >");
  if(p==P_COPY){desk=SendMessageW(cDesk,BM_GETCHECK,0,0)==BST_CHECKED;prog=0;CloseHandle(CreateThread(0,0,copier,0,0,0));}else SetFocus(bNext);InvalidateRect(win,0,FALSE);}
static int copied;
static LRESULT CALLBACK proc(HWND h,UINT m,WPARAM w,LPARAM l){switch(m){
  case WM_TIMER:frame++;if(page==P_COPY){int g=done1000-prog;if(g>0)prog+=g>2?2+(frame%5==0):g;if(copied&&prog>=1000){MessageBeep(MB_ICONASTERISK);go(P_DONE);}}InvalidateRect(h,0,FALSE);return 0;
  case WM_COPIED:if(w)copied=1;else go(P_FAIL);return 0;
  case WM_ERASEBKGND:return 1;
  case WM_CTLCOLORSTATIC:{int white=(HWND)l==cRun;static HBRUSH tan;if(!tan)tan=CreateSolidBrush(RGB(236,233,216));SetBkColor((HDC)w,white?RGB(255,255,255):RGB(236,233,216));return (LRESULT)(white?GetStockObject(WHITE_BRUSH):(HGDIOBJ)tan);}
  case WM_NCHITTEST:{POINT p={(short)LOWORD(l),(short)HIWORD(l)};ScreenToClient(h,&p);return p.y<FY&&p.x<CW+2*FX-30?HTCAPTION:HTCLIENT;}
  case WM_LBUTTONUP:if((short)HIWORD(l)<FY&&(short)LOWORD(l)>=CW+2*FX-30)SendMessageW(h,WM_CLOSE,0,0);return 0;
  case WM_PAINT:{PAINTSTRUCT p;HDC d=BeginPaint(h,&p),q=CreateCompatibleDC(d);HBITMAP b=CreateCompatibleBitmap(d,CW+2*FX,CH+FY+FX);HGDIOBJ o=SelectObject(q,b);paint(q);BitBlt(d,0,0,CW+2*FX,CH+FY+FX,q,0,0,SRCCOPY);SelectObject(q,o);DeleteObject(b);DeleteDC(q);EndPaint(h,&p);return 0;}
  case WM_COMMAND:switch(LOWORD(w)){
    case B_NEXT:if(page==P_DONE){if(SendMessageW(cRun,BM_GETCHECK,0,0)==BST_CHECKED){wchar_t e[1024];_snwprintf(e,1023,L"%ls\\TankerWatch.exe",dir);ShellExecuteW(h,L"open",e,0,dir,SW_SHOWNORMAL);}DestroyWindow(h);}else if(page==P_FAIL)DestroyWindow(h);else if(page<P_COPY)go(page+1);break;
    case B_BACK:if(page==P_KEY||page==P_WHERE)go(page-1);break;
    case B_CANCEL:case IDCANCEL:SendMessageW(h,WM_CLOSE,0,0);}return 0;
  case WM_CLOSE:if(page>=P_DONE)DestroyWindow(h);else if(MessageBoxW(h,L"Abandon ship? TankerWatch will not be installed.",L"TankerWatch Setup",MB_YESNO|MB_ICONQUESTION)==IDYES){if(page==P_COPY)stop=1;else if(page<P_COPY)DestroyWindow(h);}return 0;
  case WM_DESTROY:PostQuitMessage(0);return 0;}return DefWindowProcW(h,m,w,l);}
static HWND ctl(const wchar_t*c,const wchar_t*t,DWORD s,int x,int y,int w,int h,int id){HWND k=CreateWindowW(c,t,WS_CHILD|WS_TABSTOP|s,x+FX,y+FY,w,h,win,(HMENU)(INT_PTR)id,0,0);SendMessageW(k,WM_SETFONT,(WPARAM)(id==E_KEY?fM:fN),0);return k;}
static HFONT font(int px,int wt,const wchar_t*n){return CreateFontW(-px,0,0,0,wt,0,0,0,0,0,0,NONANTIALIASED_QUALITY,0,n);}
int WINAPI WinMain(HINSTANCE i,HINSTANCE p,LPSTR c,int s){(void)p;(void)c;
  if(SHGetFolderPathW(0,CSIDL_LOCAL_APPDATA|CSIDL_FLAG_CREATE,0,0,dir)){MessageBoxW(0,L"Your Windows user folder could not be found.",L"TankerWatch Setup",MB_ICONERROR);return 1;}
  wcsncat(dir,L"\\Programs\\TankerWatch",MAX_PATH-wcslen(dir)-1);
  fT=font(26,700,L"Verdana");fC=font(16,700,L"Trebuchet MS");fH=font(15,700,L"Tahoma");fN=font(15,400,L"Tahoma");fM=font(20,700,L"Courier New");
  WNDCLASSW k={0};k.lpfnWndProc=proc;k.hInstance=i;k.hCursor=LoadCursor(0,IDC_ARROW);k.hIcon=LoadIconW(i,L"APP");k.lpszClassName=L"TWSetup";RegisterClassW(&k);
  DWORD st=WS_POPUP|WS_SYSMENU|WS_MINIMIZEBOX|WS_CLIPCHILDREN;int W=CW+2*FX,H=CH+FY+FX;
  win=CreateWindowW(L"TWSetup",L"TankerWatch Setup",st,(GetSystemMetrics(SM_CXSCREEN)-W)/2,(GetSystemMetrics(SM_CYSCREEN)-H)/2,W,H,0,0,i,0);
  SetWindowRgn(win,CreateRoundRectRgn(0,0,W+1,H+12,14,14),FALSE);
  eKey=ctl(L"EDIT",L"SHIP-AH0Y-BLUB-0000",WS_BORDER|ES_UPPERCASE|ES_CENTER,24,140,360,34,E_KEY);SendMessageW(eKey,EM_SETLIMITTEXT,28,0);
  cDesk=ctl(L"BUTTON",L"Put a ship on my desktop",BS_AUTOCHECKBOX,24,156,400,26,C_DESK);cRun=ctl(L"BUTTON",L"Start TankerWatch now",BS_AUTOCHECKBOX,184,262,300,26,C_RUN);SendMessageW(cDesk,BM_SETCHECK,BST_CHECKED,0);SendMessageW(cRun,BM_SETCHECK,BST_CHECKED,0);
  bBack=ctl(L"BUTTON",L"< Back",WS_VISIBLE,322,374,88,30,B_BACK);bNext=ctl(L"BUTTON",L"Next >",WS_VISIBLE|BS_DEFPUSHBUTTON,412,374,88,30,B_NEXT);bCancel=ctl(L"BUTTON",L"Cancel",WS_VISIBLE,518,374,88,30,B_CANCEL);
  go(P_HELLO);ShowWindow(win,s);SetTimer(win,1,33,0);MSG m;while(GetMessageW(&m,0,0,0)>0){if(IsDialogMessageW(win,&m))continue;TranslateMessage(&m);DispatchMessageW(&m);}return 0;}
