"""Behavior checks for image integrity, missing requirements and no-activate capture."""
import argparse
import copy
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "background-visual-check/scripts"
sys.path.insert(0, str(SCRIPTS))
from PIL import Image, ImageDraw
from visual_evidence import capture_record, digest, file_info, gate, read_json, write_json

OUT = ROOT / "work/test"


class EvidenceChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OUT.mkdir(parents=True, exist_ok=True)
        image = Image.new("RGB", (480, 320), "#e8f0f8")
        draw = ImageDraw.Draw(image)
        draw.rectangle((20, 20, 220, 120), fill="#145c80")
        draw.text((25, 150), "visual evidence fixture", fill="black")
        cls.image = OUT / "source.png"
        image.save(cls.image)
        cls.capture = OUT / "capture.json"
        write_json(cls.capture, capture_record(cls.image, "test-fixture", "controlled evidence image"))
        cls.requirements = OUT / "requirements.json"
        write_json(cls.requirements, {"requirements": [{"id": "card", "description": "Blue card exists", "kind": "appearance"}]})
        cls.review = {"capture": str(cls.capture), "scope": {"target": "fixture", "state": "generated final fixture",
            "identity_confirmed": True, "freshness_confirmed": True, "coverage_complete": True},
            "inspected_images": [file_info(cls.image)],
            "checks": [{"id": "card", "status": "pass", "observation": "Controlled blue rectangle within bounds", "evidence": [file_info(cls.image)]}]}

    def verdict(self, review, requirements=None):
        dest = OUT / "review.json"
        write_json(dest, review)
        return gate(argparse.Namespace(requirements=requirements or self.requirements, review=dest, out=OUT / "verdict.json"))

    def test_complete_evidence_can_pass(self):
        self.assertEqual(self.verdict(self.review)[1], 0)

    def test_missing_requirement_cannot_pass(self):
        req = OUT / "extra-requirement.json"
        write_json(req, {"requirements": [
            {"id": "card", "description": "Blue card exists"}, {"id": "title", "description": "Title is complete"}]})
        self.assertEqual(self.verdict(self.review, req)[1], 3)

    def test_changed_file_cannot_pass(self):
        review = copy.deepcopy(self.review)
        review["checks"][0]["evidence"][0]["sha256"] = "0" * 64
        self.assertEqual(self.verdict(review)[1], 3)

    def test_missing_original_inspection_cannot_pass(self):
        review = copy.deepcopy(self.review)
        review["inspected_images"] = []
        self.assertEqual(self.verdict(review)[1], 3)

    def test_unrelated_image_cannot_replace_current_capture(self):
        other = OUT / "unrelated.png"
        Image.new("RGB", (100, 100), "red").save(other)
        review = copy.deepcopy(self.review)
        review["inspected_images"].append(file_info(other))
        review["checks"][0]["evidence"] = [file_info(other)]
        self.assertEqual(self.verdict(review)[1], 3)

    def test_verified_crop_can_be_evidence(self):
        from visual_evidence import prepare
        prepare(argparse.Namespace(image=self.image, out=OUT / "crops", tile=1100, region=["card:20,20,200,100"]))
        crop = OUT / "crops/card-2x.png"
        review = copy.deepcopy(self.review)
        review["inspected_images"].append(file_info(crop))
        review["checks"][0]["evidence"] = [file_info(crop)]
        review["preparations"] = [str(OUT / "crops/prepare.json")]
        self.assertEqual(self.verdict(review)[1], 0)

    def test_known_failure_remains_failure(self):
        review = copy.deepcopy(self.review)
        review["checks"][0]["status"] = "fail"
        self.assertEqual(self.verdict(review)[1], 2)

    def test_unconfirmed_freshness_cannot_pass(self):
        review = copy.deepcopy(self.review)
        review["scope"]["freshness_confirmed"] = False
        self.assertEqual(self.verdict(review)[1], 3)

    def test_static_image_cannot_prove_behavior(self):
        req = OUT / "behavior.json"
        write_json(req, {"requirements": [{"id": "card", "description": "Click updates order status", "kind": "behavior"}]})
        self.assertEqual(self.verdict(self.review, req)[1], 3)

    def click_case(self, status="verified", missing=False, wrong_target=False, matched=True):
        req=OUT/'click-requirements.json'
        write_json(req,{"requirements":[{"id":"card","description":"Click changes the expected state","kind":"behavior","requires_click_result":True}]})
        capture=read_json(self.capture);capture['source']['target']={'id':'test-target'}
        capture_path=OUT/'click-after-capture.json';write_json(capture_path,capture)
        action={'kind':'background-click','status':status,'click_attempted':True,'stage':'dispatched_once','action_id':'test-action',
                'expected_before':{'matched':False},'observed_after':{'matched':matched},
                'target':{'id':'wrong-target' if wrong_target else 'test-target'},'before':file_info(capture_path),'after':file_info(capture_path)}
        action_path=OUT/'click-action.json';write_json(action_path,action)
        review=copy.deepcopy(self.review);review['capture']=str(capture_path)
        if not missing:review['checks'][0]['evidence'].append(file_info(action_path))
        return self.verdict(review,req)

    def test_verified_click_result_can_support_behavior(self):self.assertEqual(self.click_case()[1],0)

    def test_uncertain_click_cannot_be_promoted_to_pass(self):self.assertEqual(self.click_case(status="uncertain")[1],3)

    def test_missing_required_click_result_cannot_pass(self):self.assertEqual(self.click_case(missing=True)[1],3)

    def test_other_target_click_result_cannot_pass(self):self.assertEqual(self.click_case(wrong_target=True)[1],3)

    def test_unmatched_click_postcondition_cannot_pass(self):self.assertEqual(self.click_case(matched=False)[1],3)

    def machine_case(self, status="pass", wrong_requirements=False, wrong_image=False, missing=False):
        req = OUT / "machine-requirements.json"
        write_json(req, {"requirements": [{"id": "card", "description": "Blue card has expected title", "kind": "text",
            "web_assertion": {"type": "text_equals", "selector": "h1", "expected": "Expected title"}}]})
        capture = read_json(self.capture)
        capture["source"]["target"] = {"url": "http://localhost/controlled-fixture"}
        capture["viewport"] = {"width": 480, "height": 320, "dpr": 1, "scrollX": 0, "scrollY": 0}
        report = {"requirements": {"sha256": "0" * 64 if wrong_requirements else digest(req)},
                  "image": {"sha256": "0" * 64 if wrong_image else digest(self.image)},
                  "url": capture["source"]["target"]["url"], "viewport": capture["viewport"],
                  "results": [{"id": "card", "type": "text_equals", "status": status, "actual": "Measured actual title"}]}
        report_path = OUT / "machine-report.json"
        write_json(report_path, report)
        if not missing:
            capture["web_assertions"] = file_info(report_path)
        capture_path = OUT / "machine-capture.json"
        write_json(capture_path, capture)
        review = copy.deepcopy(self.review)
        review["capture"] = str(capture_path)
        return self.verdict(review, req)

    def test_machine_failure_overrides_wrong_reviewer_pass(self):
        self.assertEqual(self.machine_case(status="fail")[1], 2)

    def test_machine_pass_still_requires_full_evidence(self):
        self.assertEqual(self.machine_case()[1], 0)

    def test_missing_required_machine_report_cannot_pass(self):
        self.assertEqual(self.machine_case(missing=True)[1], 3)

    def test_machine_report_from_other_requirements_cannot_pass(self):
        self.assertEqual(self.machine_case(wrong_requirements=True)[1], 3)

    def test_machine_report_from_other_screenshot_cannot_pass(self):
        self.assertEqual(self.machine_case(wrong_image=True)[1], 3)

    def test_blank_capture_cannot_pass(self):
        image = OUT / "blank.png"
        Image.new("RGB", (480, 320), "white").save(image)
        metadata = OUT / "blank-capture.json"
        write_json(metadata, capture_record(image, "test", "blank"))
        review = copy.deepcopy(self.review)
        review.update(capture=str(metadata), inspected_images=[file_info(image)])
        review["checks"][0]["evidence"] = [file_info(image)]
        self.assertEqual(self.verdict(review)[1], 3)

    def test_difference_detects_actual_change(self):
        from visual_evidence import compare
        image = Image.open(self.image).copy()
        ImageDraw.Draw(image).rectangle((300, 100, 450, 280), fill="red")
        modified = OUT / "modified.png"
        image.save(modified)
        record, code = compare(argparse.Namespace(image=modified, reference=self.image, out=OUT / "diff", region=None, pixel_threshold=8))
        self.assertEqual(code, 0)
        self.assertGreater(record["changed_pixel_ratio"], 0.1)
        self.assertNotEqual(record["status"], "pass")

    def test_mismatched_size_is_not_stretched(self):
        from visual_evidence import compare
        small = OUT / "small.png"
        Image.open(self.image).resize((240, 160)).save(small)
        self.assertEqual(compare(argparse.Namespace(image=small, reference=self.image, out=OUT / "mismatch", region=None, pixel_threshold=8))[1], 3)


class NativeCaptureChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.child = subprocess.Popen([sys.executable, str(ROOT / "tests/native_fixture.py")], stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        line = cls.child.stdout.readline()
        if not line:
            raise RuntimeError(cls.child.stderr.read())
        cls.hwnd = json.loads(line)["hwnd"]

    @classmethod
    def tearDownClass(cls):
        cls.child.terminate()
        cls.child.wait(timeout=5)

    def test_offscreen_native_capture(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "window_capture.py"), "capture", "--hwnd", self.hwnd,
                                 "--out", str(OUT / "native")], capture_output=True, timeout=20, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        record = read_json(OUT / "native/capture.json")
        self.assertTrue(record["no_activation_apis_used"])
        self.assertEqual(record["image"]["width"], 800)
        self.assertEqual(record["image"]["height"], 420)
        self.assertFalse(record["image"]["suspicious_blank"])

    def test_target_must_be_unique(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "window_capture.py"), "capture", "--title", "this-fixture-does-not-exist-7fc2",
                                 "--out", str(OUT / "no-target")], capture_output=True, timeout=20, encoding="utf-8")
        self.assertEqual(result.returncode, 3)
        self.assertNotIn("image", json.loads(result.stdout))

    def test_minimized_window_is_not_restored(self):
        from window_capture import Windows
        win = Windows()
        win.user.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        hwnd = int(self.hwnd, 0)
        try:
            win.user.ShowWindow(hwnd, 7)  # own fixture: SW_SHOWMINNOACTIVE
            result = subprocess.run([sys.executable, str(SCRIPTS / "window_capture.py"), "capture", "--hwnd", self.hwnd,
                                     "--out", str(OUT / "minimized")], capture_output=True, timeout=20, encoding="utf-8")
            self.assertEqual(result.returncode, 3)
            self.assertTrue(win.user.IsIconic(hwnd))
        finally:
            win.user.ShowWindow(hwnd, 4)  # own offscreen fixture only


if __name__ == "__main__":
    unittest.main(verbosity=2)
