import json
from pathlib import Path
import subprocess
import sys
import unittest
import uuid

ROOT=Path(__file__).resolve().parents[1];SCRIPTS=ROOT/'background-visual-check/scripts'
OUT=ROOT/'work/visual/click-upgrade'/('run-'+uuid.uuid4().hex[:10]);OUT.mkdir(parents=True)
sys.path.insert(0,str(SCRIPTS))
from visual_evidence import read_json,write_json

def command(args,expected=0,timeout=40):
    run=subprocess.run([str(a) for a in args],capture_output=True,encoding='utf-8',timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
    if run.returncode!=expected:raise AssertionError(f'Expected {expected}, got {run.returncode}: {run.stdout}\n{run.stderr}')
    return json.loads(run.stdout if run.stdout.strip() else run.stderr)

class BrowserClicks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session=OUT/'browser-session';cls.tool=SCRIPTS/'browser_click.mjs'
        cls.state=command(['node',cls.tool,'start','--url',(ROOT/'tests/click_fixture.html').as_uri(),'--session',cls.session,'--width','1000','--height','800'])
        cls.capture=Path(cls.state['initial_capture']);cls.count=0
    @classmethod
    def tearDownClass(cls):
        command(['node',cls.tool,'stop','--session',cls.session])
    def fresh(self,name):
        out=OUT/name
        command(['node',SCRIPTS/'browser_capture.mjs','capture','--endpoint',self.state['endpoint'],'--target',self.state['target'],'--out',out])
        return out/'capture.json'
    def action(self,name,extra,expected=0,capture=None):
        return command(['node',self.tool,'click','--session',self.session,'--capture',capture or self.fresh(name+'-source'),'--out',OUT/name,*extra],expected)
    def count_text(self):
        path=self.fresh('count-'+uuid.uuid4().hex[:5]);dom=read_json(read_json(path)['dom']['path'])
        return next(x['text'] for x in dom['elements'] if x['id']=='count') if any(x['id']=='count' for x in dom['elements']) else dom['text']
    def test_01_selector_and_coordinate_click_change_real_page(self):
        self.assertEqual(read_json(self.capture)['viewport']['width'],1000)
        first=self.action('browser-selector',['--selector','#increment','--target-text','计数 +1','--expect-selector','#count','--expect-text','Count: 1'],capture=self.capture)
        self.assertEqual(first['status'],'verified');self.assertTrue(first['click_attempted'])
        current=Path(first['after']['path']);dom=read_json(read_json(current)['dom']['path']);r=next(x['rect'] for x in dom['elements'] if x['id']=='increment')
        second=self.action('browser-coordinate',['--selector','#increment','--x',str(r['x']+r['width']/2),'--y',str(r['y']+r['height']/2),'--expect-selector','#count','--expect-text','Count: 2'],capture=current)
        self.assertEqual(second['status'],'verified')
    def test_02_covered_disabled_ambiguous_and_outside_are_blocked(self):
        for i,selector in enumerate(['#covered','#disabled','.duplicate','#far']):
            result=self.action('browser-blocked-'+str(i),['--selector',selector],2)
            self.assertEqual(result['status'],'blocked');self.assertFalse(result['click_attempted'])
    def test_03_hover_overlay_is_rechecked_before_press(self):
        result=self.action('browser-hover',['--selector','#hover'],2)
        self.assertFalse(result['click_attempted'])
    def test_04_stale_and_wrong_target_are_blocked(self):
        source=self.fresh('stale-source');metadata=read_json(source)
        metadata['captured_at']='2000-01-01T00:00:00Z';stale=OUT/'stale.json';write_json(stale,metadata)
        self.assertFalse(self.action('browser-stale',['--selector','#increment'],2,capture=stale)['click_attempted'])
        metadata=read_json(source);metadata['source']['target']['id']='wrong-id';wrong=OUT/'wrong-target.json';write_json(wrong,metadata)
        self.assertFalse(self.action('browser-wrong',['--selector','#increment'],2,capture=wrong)['click_attempted'])
    def test_05_missing_effect_stays_uncertain(self):
        result=self.action('browser-no-effect',['--selector','#no-effect','--expect-selector','#count','--expect-text','Count: 999','--timeout','0.3'],3)
        self.assertTrue(result['click_attempted']);self.assertEqual(result['status'],'uncertain')
    def test_06_no_postcondition_is_never_verified_and_not_replayed(self):
        result=self.action('browser-unverified',['--selector','#increment'],3)
        self.assertEqual(result['status'],'uncertain');self.assertTrue(result['click_attempted'])
        self.action('browser-unverified',['--selector','#increment'],1)
    def test_07_already_satisfied_result_is_not_clicked_again(self):
        result=self.action('browser-already',['--selector','#increment','--expect-selector','#count','--expect-text','Count: 3'],2)
        self.assertFalse(result['click_attempted'])
    def test_08_existing_cdp_click_keeps_session_alive(self):
        current=self.fresh('existing-source')
        result=command(['node',self.tool,'click','--endpoint',self.state['endpoint'],'--target',self.state['target'],'--capture',current,'--out',OUT/'browser-existing',
                        '--selector','#increment','--expect-selector','#count','--expect-text','Count: 4'])
        self.assertEqual(result['status'],'verified')
        self.assertEqual(command(['node',self.tool,'status','--session',self.session])['status'],'running')

    def test_09_text_locator_finds_one_interactive_control(self):
        result=self.action('browser-text',['--text','计数 +1','--expect-selector','#count','--expect-text','Count: 5'])
        self.assertEqual(result['status'],'verified')

    def test_10_changed_page_state_invalidates_old_screenshot(self):
        result=self.action('browser-changed-state',['--selector','#increment'],2,capture=self.capture)
        self.assertFalse(result['click_attempted'])

    def test_11_shutdown_tolerates_temporary_windows_reader(self):
        if sys.platform!='win32':self.skipTest('Windows file-sharing regression')
        import ctypes as C
        from ctypes import wintypes as W
        import threading
        import time
        kernel=C.WinDLL('kernel32',use_last_error=True)
        kernel.CreateFileW.argtypes=[W.LPCWSTR,W.DWORD,W.DWORD,C.c_void_p,W.DWORD,W.DWORD,W.HANDLE]
        kernel.CreateFileW.restype=W.HANDLE;kernel.CloseHandle.argtypes=[W.HANDLE]
        # Permit reads and writes, but deliberately withhold FILE_SHARE_DELETE.
        handle=kernel.CreateFileW(str(self.session/'session.json'),0x80000000,3,None,3,128,None)
        if handle==C.c_void_p(-1).value:raise C.WinError(C.get_last_error())
        observed=threading.Event();finished=threading.Event()
        def release_reader():
            try:
                deadline=time.monotonic()+8
                while time.monotonic()<deadline and not finished.is_set():
                    if list(self.session.glob('session.json.*.tmp')):
                        observed.set();time.sleep(.25);break
                    time.sleep(.01)
            finally:kernel.CloseHandle(handle)
        reader=threading.Thread(target=release_reader);reader.start()
        try:
            result=command(['node',self.tool,'stop','--session',self.session])
            self.assertEqual(result['status'],'stopped')
            self.assertTrue(observed.is_set(),'The reader must overlap the state replacement')
        finally:finished.set();reader.join(timeout=10)

class NativeClicks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.child=subprocess.Popen([sys.executable,str(ROOT/'tests/native_click_fixture.py')],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
        line=cls.child.stdout.readline()
        if not line:raise RuntimeError(cls.child.stderr.read())
        cls.info=json.loads(line);cls.tool=SCRIPTS/'window_click.py'
    @classmethod
    def tearDownClass(cls):cls.child.terminate();cls.child.wait(timeout=5)
    def fresh(self,name):
        out=OUT/name;command([sys.executable,SCRIPTS/'window_capture.py','capture','--hwnd',self.info['hwnd'],'--client-only','--out',out]);return out/'capture.json'
    def action(self,name,extra,expected=0,capture=None):
        return command([sys.executable,self.tool,'click','--hwnd',self.info['hwnd'],'--capture',capture or self.fresh(name+'-source'),'--out',OUT/name,*extra],expected)
    def test_01_push_button_notification_changes_counter(self):
        result=self.action('native-button',['--control-id','1001','--target-text','Increment','--expect-control-id','1002','--expect-text','Count: 1'])
        self.assertEqual(result['status'],'verified');self.assertEqual(result['backend'],'Win32.WM_COMMAND.BN_CLICKED')
    def test_02_client_coordinate_changes_real_app_state(self):
        result=self.action('native-coordinate',['--x','100','--y','310','--method','client-messages','--expect-control-id','1005','--expect-text','Client: 1'])
        self.assertEqual(result['status'],'verified')
    def test_03_disabled_and_covered_controls_are_not_invoked(self):
        for i,id in enumerate([1003,1004]):
            result=self.action('native-blocked-'+str(i),['--control-id',str(id)],2);self.assertFalse(result['click_attempted'])
    def test_04_stale_capture_is_not_used(self):
        source=read_json(self.fresh('native-stale-source'));source['captured_at']='2000-01-01T00:00:00+00:00';name=OUT/'native-stale.json';write_json(name,source)
        self.assertFalse(self.action('native-stale',['--control-id','1001'],2,capture=name)['click_attempted'])
    def test_05_native_no_postcondition_is_uncertain_and_once_only(self):
        result=self.action('native-unverified',['--control-id','1001'],3);self.assertTrue(result['click_attempted'])
        self.action('native-unverified',['--control-id','1001'],1)
    def test_06_native_already_satisfied_result_is_blocked(self):
        result=self.action('native-already',['--control-id','1001','--expect-control-id','1002','--expect-text','Count: 2'],2)
        self.assertFalse(result['click_attempted'])

    def test_07_native_coordinates_use_button_notification_by_default(self):
        result=self.action('native-coordinate-button',['--x','100','--y','100','--expect-control-id','1002','--expect-text','Count: 3'])
        self.assertEqual(result['status'],'verified');self.assertEqual(result['backend'],'Win32.WM_COMMAND.BN_CLICKED')

    def test_08_native_custom_surface_requires_explicit_method(self):
        result=self.action('native-custom-default',['--x','100','--y','310'],2)
        self.assertFalse(result['click_attempted'])

    def test_09_native_button_does_not_use_raw_mouse_message_path(self):
        result=self.action('native-button-raw-blocked',['--x','100','--y','100','--method','client-messages'],2)
        self.assertFalse(result['click_attempted'])

if __name__=='__main__':
    print(json.dumps({'test_output':str(OUT)}),flush=True)
    unittest.main(verbosity=2)
