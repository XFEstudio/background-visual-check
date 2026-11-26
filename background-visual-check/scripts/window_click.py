"""Targeted Win32 background clicks; never moves the system cursor or activates a window."""
import argparse
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

from window_capture import Windows
from visual_evidence import digest,file_info,now,read_json,write_json

class Blocked(ValueError):pass

class Native(Windows):
    def __init__(self):
        super().__init__()
        signatures=[
            ('EnumChildWindows',[W.HWND,self.callback_type,W.LPARAM],W.BOOL),
            ('GetClassNameW',[W.HWND,W.LPWSTR,C.c_int],C.c_int),
            ('IsChild',[W.HWND,W.HWND],W.BOOL),('GetParent',[W.HWND],W.HWND),
            ('IsWindowEnabled',[W.HWND],W.BOOL),('GetDlgCtrlID',[W.HWND],C.c_int),
            ('GetWindowLongW',[W.HWND,C.c_int],W.LONG),
            ('ScreenToClient',[W.HWND,C.POINTER(W.POINT)],W.BOOL),
            ('ClientToScreen',[W.HWND,C.POINTER(W.POINT)],W.BOOL),
            ('ChildWindowFromPointEx',[W.HWND,W.POINT,W.UINT],W.HWND),
            ('SendMessageTimeoutW',[W.HWND,W.UINT,W.WPARAM,W.LPARAM,W.UINT,W.UINT,C.POINTER(C.c_size_t)],C.c_ssize_t),
        ]
        for name,params,result in signatures:
            function=getattr(self.user,name);function.argtypes=params;function.restype=result
    def control(self,hwnd):
        item=self.info(hwnd);name=C.create_unicode_buffer(256);self.user.GetClassNameW(hwnd,name,len(name))
        item.update(class_name=name.value,control_id=self.user.GetDlgCtrlID(hwnd),enabled=bool(self.user.IsWindowEnabled(hwnd)))
        return item
    def controls(self,root):
        result=[]
        @self.callback_type
        def collect(hwnd,_):
            try:result.append(self.control(hwnd))
            except (OSError,ValueError):pass
            return True
        self.user.EnumChildWindows(root,collect,0)
        return result
    def choose(self,root,hwnd=None,control_id=None):
        if hwnd is not None:
            chosen=int(hwnd,0)
            if not self.user.IsChild(root,chosen):raise Blocked('Control does not belong to the specified root window')
            return self.control(chosen)
        matches=[x for x in self.controls(root) if x['control_id']==control_id]
        if len(matches)!=1:raise Blocked(f'Control id must match one child, found {len(matches)}')
        return matches[0]
    def hit(self,root,x,y):
        current=root;point=W.POINT(x,y)
        for _ in range(32):
            child=self.user.ChildWindowFromPointEx(current,point,1)  # skip invisible; do not skip disabled/covering controls
            if not child or child==current:return current,point
            screen=W.POINT(point.x,point.y)
            if not self.user.ClientToScreen(current,C.byref(screen)) or not self.user.ScreenToClient(child,C.byref(screen)):raise Blocked('Coordinate transform failed')
            current,point=child,screen
        raise Blocked('Native child hierarchy is too deep')
    def send(self,hwnd,message,wparam,lparam):
        returned=C.c_size_t();C.set_last_error(0)
        ok=self.user.SendMessageTimeoutW(hwnd,message,wparam,lparam,0x22,1500,C.byref(returned))
        if not ok:raise TimeoutError(f'Window message timed out or failed ({C.get_last_error()}); action might already have been handled')
        return returned.value

def screenshot(hwnd,out):
    command=[sys.executable,str(Path(__file__).with_name('window_capture.py')),'capture','--hwnd',hex(hwnd),'--client-only','--out',str(out)]
    run=subprocess.run(command,capture_output=True,encoding='utf-8',timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
    if run.returncode:raise Blocked('Background screenshot failed: '+run.stdout.strip()+run.stderr.strip())
    return read_json(Path(out)/'capture.json')

def condition(native,root,args):
    item=native.choose(root,control_id=args.expect_control_id)
    return {'control':item['hwnd'],'text':item['title'],'expected':args.expect_text,'matched':item['title']==args.expect_text}

def click(args):
    if args.x is None and args.y is not None or args.y is None and args.x is not None:raise ValueError('Supply both --x and --y')
    coordinates=args.x is not None
    if args.method=='client-messages' and not coordinates:raise ValueError('client-messages requires explicit client --x/--y')
    if not coordinates and (args.control_hwnd is None)==(args.control_id is None):raise ValueError('Specify one --control-hwnd/--control-id or client screenshot --x/--y')
    if coordinates and args.control_hwnd is not None and args.control_id is not None:raise ValueError('Use at most one control guard for a coordinate click')
    if (args.expect_control_id is None)!=(args.expect_text is None):raise ValueError('--expect-control-id and --expect-text must be used together')
    if not 1<=args.max_age<=300 or not .1<=args.timeout<=60:raise ValueError('max-age must be 1..300 seconds and timeout .1..60')
    out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=True)
    journal=out/'action.json'
    with journal.open('x',encoding='utf-8') as stream:stream.write('{}')  # no replay in the same directory
    record={'kind':'background-click','action_id':str(uuid.uuid4()),'created_at':now(),'status':'blocked','click_attempted':False,
            'no_system_cursor_or_activation_apis_used':True,'warnings':[]}
    write_json(journal,record)
    native=Native();before_fore=native.user.GetForegroundWindow() or 0;root=None
    try:
        previous_path=Path(args.capture).resolve();previous=read_json(previous_path)
        if previous.get('status')!='captured' or not previous.get('client_only'):raise Blocked('Use an inspected --client-only captured window image')
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(previous['captured_at'])).total_seconds()
        if age < -5 or age>args.max_age:raise Blocked('Screenshot is stale; recapture and inspect')
        image=Path(previous['image']['path'])
        if not image.is_absolute():image=previous_path.parent/image
        if digest(image)!=previous['image']['sha256']:raise Blocked('Previous screenshot was changed')
        target=previous['source']['target'];root=int(target['hwnd'],0)
        if args.hwnd is not None and root!=int(args.hwnd,0):raise Blocked('Capture belongs to another window')
        current=native.info(root)
        if current['pid']!=target['pid'] or current['rect_xyxy']!=target['rect_xyxy']:raise Blocked('Window identity or bounds changed')
        if current['minimized'] or current['cloaked'] or not current['visible']:raise Blocked('Window is hidden or minimized; no restore attempted')
        record['target']=current;record['prior_capture']=file_info(previous_path)
        before=screenshot(root,out/'before');record['before']=file_info(out/'before/capture.json')
        if before['image']['sha256']!=previous['image']['sha256']:raise Blocked('Window pixels changed since inspection; no click sent')
        selected=None
        if args.control_hwnd is not None or args.control_id is not None:selected=native.choose(root,args.control_hwnd,args.control_id)
        if coordinates:
            x,y=args.x,args.y
        else:
            left,top,right,bottom=selected['rect_xyxy'];point=W.POINT((left+right)//2,(top+bottom)//2)
            if not native.user.ScreenToClient(root,C.byref(point)):raise Blocked('Control coordinate mapping failed')
            x,y=point.x,point.y
        width,height=before['image']['width'],before['image']['height']
        if not 0<=x<min(width,32768) or not 0<=y<min(height,32768):raise Blocked('Point is outside the client screenshot')
        hit,local=native.hit(root,x,y)
        if selected:
            selected_hwnd=int(selected['hwnd'],0)
            if hit!=selected_hwnd and not native.user.IsChild(selected_hwnd,hit):raise Blocked('Chosen control is covered by another native child at the click point')
        for_ancestor=hit
        while for_ancestor:
            if not native.user.IsWindowEnabled(for_ancestor):raise Blocked('Target or ancestor is disabled')
            if for_ancestor==root:break
            for_ancestor=native.user.GetParent(for_ancestor)
        hit_info=native.control(hit)
        if args.target_text is not None and hit_info['title']!=args.target_text:raise Blocked('Target text changed')
        record['resolved_target']={'control':selected or hit_info,'point_in_root_client':[x,y],'receiver':hex(hit),'point_in_receiver':[local.x,local.y]}
        has_expectation=args.expect_control_id is not None
        if has_expectation:
            record['expected_before']=condition(native,root,args)
            if record['expected_before']['matched']:raise Blocked('Expected result already exists; refusing a potentially duplicate action')
        notify_control=selected if not coordinates else hit_info if args.method=='auto' else None
        if notify_control is not None:
            selected_hwnd=int(notify_control['hwnd'],0)
            class_name=notify_control['class_name'].lower();style=native.user.GetWindowLongW(selected_hwnd,-16)
            if not (class_name=='button' or class_name.startswith('windowsforms10.button')) or style&15 not in (0,1):
                raise Blocked('Auto supports native push buttons only. Use client-messages only for a drawing surface with tested background message support')
            identifier=notify_control['control_id'];parent=native.user.GetParent(selected_hwnd)
            if not parent or not 1<=identifier<=65535:raise Blocked('Push button has no supported parent/control id')
            record['backend']='Win32.WM_COMMAND.BN_CLICKED';record['click_attempted']=True;record['status']='uncertain';record['stage']='notification_may_be_delivered';write_json(journal,record)
            native.send(parent,0x111,identifier,selected_hwnd)
        else:
            if hit_info['class_name'].lower()=='button' or hit_info['class_name'].lower().startswith('windowsforms10.button'):
                raise Blocked('Use auto control notification for native buttons; client mouse messages are reserved for tested drawing surfaces')
            record['backend']='Win32.client_mouse_messages';record['click_attempted']=True;record['status']='uncertain';record['stage']='press_may_be_delivered';write_json(journal,record)
            packed=(local.x&65535)|((local.y&65535)<<16)
            native.send(hit,0x201,1,packed)
            record['stage']='release_may_be_delivered';write_json(journal,record);native.send(hit,0x202,0,packed)
        record['stage']='dispatched_once'
        if has_expectation:
            deadline=time.monotonic()+args.timeout
            while time.monotonic()<deadline:
                record['observed_after']=condition(native,root,args)
                if record['observed_after']['matched']:break
                time.sleep(.1)
            record['status']='verified' if record.get('observed_after',{}).get('matched') else 'uncertain'
        if record['status']=='uncertain':record['warnings'].append('One action was sent; outcome is unconfirmed. Do not repeat automatically.')
    except Exception as error:
        record['status']='uncertain' if record['click_attempted'] else 'blocked' if isinstance(error,Blocked) else 'error'
        record['reason']=str(error)
    finally:
        if root and record['click_attempted']:
            try:screenshot(root,out/'after');record['after']=file_info(out/'after/capture.json')
            except Exception as error:record['status']='uncertain';record['warnings'].append('After-click screenshot failed: '+str(error))
        after_fore=native.user.GetForegroundWindow() or 0
        record.update(foreground_before=hex(before_fore),foreground_after=hex(after_fore),foreground_unchanged=before_fore==after_fore)
        if root and before_fore!=after_fore:
            try:
                after_pid=native.info(after_fore)['pid'] if after_fore else None
                if after_pid==record.get('target',{}).get('pid'):
                    record['status']='uncertain';record['warnings'].append('Target process gained foreground; stop interaction. User switching concurrently is also possible.')
            except ValueError:pass
        record['finished_at']=now();write_json(journal,record)
    return record

def main():
    parser=argparse.ArgumentParser(description=__doc__);commands=parser.add_subparsers(dest='command',required=True)
    p=commands.add_parser('controls');p.add_argument('--hwnd',required=True)
    p=commands.add_parser('click');p.add_argument('--capture',required=True);p.add_argument('--out',required=True);p.add_argument('--hwnd')
    p.add_argument('--control-hwnd');p.add_argument('--control-id',type=int);p.add_argument('--x',type=int);p.add_argument('--y',type=int)
    p.add_argument('--target-text');p.add_argument('--expect-control-id',type=int);p.add_argument('--expect-text')
    p.add_argument('--method',choices=['auto','client-messages'],default='auto')
    p.add_argument('--timeout',type=float,default=5);p.add_argument('--max-age',type=float,default=120)
    args=parser.parse_args()
    try:
        if args.command=='controls':
            native=Native();root=int(args.hwnd,0);result={'root':native.info(root),'controls':native.controls(root)}
        else:result=click(args)
        print(json.dumps(result,ensure_ascii=False,indent=2));return {'blocked':2,'uncertain':3,'error':1}.get(result.get('status'),0)
    except Exception as error:print(json.dumps({'status':'error','error':str(error)},ensure_ascii=False),file=sys.stderr);return 1
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8');sys.stderr.reconfigure(encoding='utf-8');sys.exit(main())
