"""Local image evidence helpers. Measurements never imply a semantic visual pass."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime, timezone

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageStat


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def file_info(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": digest(path)}


def image_info(path):
    result = file_info(path)
    with Image.open(path) as original:
        result.update(width=original.width, height=original.height)
        sample = original.convert("RGB")
        sample.thumbnail((512, 512))
        stats = ImageStat.Stat(sample)
        result["channel_stddev"] = [round(x, 3) for x in stats.stddev]
        result["suspicious_blank"] = max(stats.stddev) < 1.5
    return result


def capture_record(image, backend, target, **extras):
    info = image_info(image)
    warnings = []
    if info["suspicious_blank"]:
        warnings.append("Nearly uniform image: inspect the actual pixels; capture may be blank.")
    return {"schema_version": 1, "kind": "capture", "status": "uncertain" if warnings else "captured",
            "captured_at": now(), "source": {"backend": backend, "target": target},
            "image": info, "warnings": warnings, **extras}


def box(text, size):
    parts = [int(x) for x in text.split(",")]
    if len(parts) != 4:
        raise ValueError("Region must be x,y,width,height")
    x, y, width, height = parts
    if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > size[0] or y + height > size[1]:
        raise ValueError(f"Region {parts} is outside image {size}")
    return x, y, x + width, y + height


def prepare(args):
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    image = Image.open(args.image).convert("RGB")
    if args.tile < 256 or args.tile > 2048:
        raise ValueError("--tile must be 256..2048")
    artifacts = []
    overview = image.copy()
    overview.thumbnail((1400, 1000))
    overview.save(out / "overview.png")
    artifacts.append({**image_info(out / "overview.png"), "role": "overview"})
    step = args.tile - 80
    for y in range(0, image.height, step):
        for x in range(0, image.width, step):
            region = (x, y, min(x + args.tile, image.width), min(y + args.tile, image.height))
            dest = out / f"tile-x{x}-y{y}.png"
            image.crop(region).save(dest)
            artifacts.append({**image_info(dest), "role": "native-scale-tile", "source_box_xyxy": list(region)})
    used = set()
    for spec in args.region:
        label, coordinates = spec.split(":", 1)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", label) or label in used:
            raise ValueError("Region names must be unique ASCII letters/digits/_/-")
        used.add(label)
        region = box(coordinates, image.size)
        crop = image.crop(region)
        dest = out / f"{label}-2x.png"
        crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.NEAREST).save(dest)
        artifacts.append({**image_info(dest), "role": "detail-2x", "source_box_xyxy": list(region)})
    record = {"source": image_info(args.image), "created_at": now(), "artifacts": artifacts,
              "notice": "View original and relevant tiles; upscaling adds no original detail."}
    write_json(out / "prepare.json", record)
    return record, 0


def compare(args):
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    image = Image.open(args.image).convert("RGB")
    reference = Image.open(args.reference).convert("RGB")
    record = {"image": image_info(args.image), "reference": image_info(args.reference), "created_at": now(),
              "notice": "Pixel measurements only; no semantic or aesthetic pass is inferred."}
    if image.size != reference.size:
        record.update(status="uncertain", reason="Image sizes differ; no automatic resize/alignment performed.")
        write_json(out / "compare.json", record)
        return record, 3
    if args.region:
        region = box(args.region, image.size)
        image, reference = image.crop(region), reference.crop(region)
        record["source_box_xyxy"] = list(region)
    difference = ImageChops.difference(reference, image)
    stats = ImageStat.Stat(difference)
    channels = difference.split()
    max_delta = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
    histogram = max_delta.histogram()
    if not 0 <= args.pixel_threshold <= 255:
        raise ValueError("Pixel threshold must be 0..255")
    record.update(status="measured", mean_absolute_error=sum(stats.mean) / 3,
                  changed_pixel_ratio=sum(histogram[args.pixel_threshold + 1:]) / (image.width * image.height),
                  pixel_threshold=args.pixel_threshold)
    canvas = Image.new("RGB", (image.width * 2 + 16, image.height + 30), "#dce1e8")
    canvas.paste(reference, (0, 30))
    canvas.paste(image, (image.width + 16, 30))
    draw = ImageDraw.Draw(canvas)
    draw.text((8, 8), "REFERENCE", fill="black")
    draw.text((image.width + 24, 8), "CURRENT", fill="black")
    canvas.save(out / "side-by-side.png")
    ImageEnhance.Brightness(difference).enhance(4).save(out / "difference-4x.png")
    record["artifacts"] = [image_info(out / name) for name in ["side-by-side.png", "difference-4x.png"]]
    write_json(out / "compare.json", record)
    return record, 0


def resolve_file(path, base):
    path = Path(path)
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def validate_evidence(item, base):
    if not isinstance(item, dict) or not item.get("path") or not item.get("sha256"):
        raise ValueError("Evidence needs path and sha256")
    path = resolve_file(item["path"], base)
    if not path.is_file() or digest(path).lower() != str(item["sha256"]).lower():
        raise ValueError(f"Missing or changed evidence: {path}")
    return path


def is_image(path):
    try:
        with Image.open(path) as im:
            im.verify()
        return True
    except (OSError, ValueError):
        return False


def validate_click_result(action, action_path, capture, original):
    if action.get("status") != "verified" or action.get("click_attempted") is not True or action.get("stage") != "dispatched_once":
        raise ValueError("Click was blocked, uncertain, or not confirmed as dispatched once")
    if action.get("observed_after", {}).get("matched") is not True or action.get("expected_before", {}).get("matched") is not False:
        raise ValueError("Click has no verified before/after postcondition transition")
    validate_evidence(action["before"], action_path.parent)
    after_path = validate_evidence(action["after"], action_path.parent)
    after = read_json(after_path)
    after_image = validate_evidence(after["image"], after_path.parent)
    if after.get("status") != "captured" or original is None or digest(after_image) != digest(original):
        raise ValueError("Click result does not refer to the current after-click screenshot")
    target = action.get("target", {})
    current = capture.get("source", {}).get("target", {})
    if not isinstance(target, dict) or not isinstance(current, dict):
        raise ValueError("Click target provenance is missing")
    if target.get("id"):
        if target["id"] != current.get("id"):
            raise ValueError("Click belongs to another browser target")
    elif target.get("hwnd"):
        if target["hwnd"] != current.get("hwnd") or target.get("pid") != current.get("pid"):
            raise ValueError("Click belongs to another native window/process")
    else:
        raise ValueError("Click target identity is missing")
    return {"action_id": action.get("action_id"), "status": "verified", "path": str(action_path)}


def gate(args):
    requirements = read_json(args.requirements).get("requirements", [])
    review = read_json(args.review)
    base = Path(args.review).resolve().parent
    reasons, rows, inspected, current_images, machine_results = [], [], set(), set(), {}
    original, capture = None, {}
    if not requirements or any(not isinstance(r, dict) or not r.get("id") or not r.get("description") for r in requirements):
        raise ValueError("Requirements must contain nonempty id and description")
    ids = [r["id"] for r in requirements]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate requirement ids")
    scope = review.get("scope", {})
    for key in ("identity_confirmed", "freshness_confirmed", "coverage_complete"):
        if scope.get(key) is not True:
            reasons.append(f"Scope is unconfirmed: {key}")
    for key in ("target", "state"):
        if not str(scope.get(key, "")).strip():
            reasons.append(f"Missing scope description: {key}")
    for item in review.get("inspected_images", []):
        try:
            path = validate_evidence(item, base)
            if not is_image(path):
                raise ValueError(f"Inspected file is not an image: {path}")
            inspected.add(str(path).casefold())
        except (ValueError, OSError) as error:
            reasons.append(str(error))
    if not inspected:
        reasons.append("No hash-verified images recorded as actually inspected")
    try:
        capture_path = resolve_file(review["capture"], base)
        capture = read_json(capture_path)
        if capture.get("status") != "captured":
            reasons.append("Capture status is not captured")
        original = validate_evidence(capture["image"], capture_path.parent)
        current_images.add(str(original).casefold())
        if str(original).casefold() not in inspected:
            reasons.append("Original capture was not recorded as inspected")
        if image_info(original)["suspicious_blank"]:
            reasons.append("Capture is nearly uniform; visual validity unconfirmed")
        if not capture.get("source", {}).get("target"):
            reasons.append("Capture target provenance is missing")
        if any(r.get("web_assertion") for r in requirements):
            try:
                assertions_path = validate_evidence(capture["web_assertions"], capture_path.parent)
                assertions = read_json(assertions_path)
                if assertions["requirements"]["sha256"] != digest(args.requirements):
                    raise ValueError("Machine assertions were run against different requirements")
                if assertions["image"]["sha256"] != digest(original):
                    raise ValueError("Machine assertions refer to a different screenshot")
                if assertions["url"] != capture["source"]["target"]["url"] or assertions["viewport"] != capture["viewport"]:
                    raise ValueError("Machine assertions refer to a different URL or viewport")
                results = assertions["results"]
                if len({r["id"] for r in results}) != len(results):
                    raise ValueError("Duplicate machine assertion ids")
                machine_results = {r["id"]: r for r in results}
            except (KeyError, ValueError, OSError) as error:
                reasons.append(f"Required machine assertions invalid: {error}")
        for manifest_name in review.get("preparations", []):
            manifest_path = resolve_file(manifest_name, base)
            manifest = read_json(manifest_path)
            source = validate_evidence(manifest["source"], manifest_path.parent)
            if source != original:
                raise ValueError(f"Prepared crops come from a different capture: {manifest_path}")
            for artifact in manifest["artifacts"]:
                derivative = validate_evidence(artifact, manifest_path.parent)
                current_images.add(str(derivative).casefold())
    except (KeyError, ValueError, OSError) as error:
        reasons.append(f"Capture evidence invalid: {error}")
    checks = review.get("checks", [])
    if not isinstance(checks, list):
        raise ValueError("checks must be a list")
    check_ids = [c.get("id") for c in checks if isinstance(c, dict)]
    if len(check_ids) != len(checks) or len(set(check_ids)) != len(check_ids):
        raise ValueError("Malformed or duplicate checks")
    if set(check_ids) - set(ids):
        reasons.append("Review contains checks absent from frozen requirements")
    lookup = {c["id"]: c for c in checks}
    for requirement in requirements:
        item = lookup.get(requirement["id"], {})
        problems, has_image, has_other, has_current = [], False, False, False
        click_results = []
        status = item.get("status", "uncertain")
        if status not in ("pass", "fail", "uncertain"):
            raise ValueError(f"Unknown status: {status}")
        if not str(item.get("observation", "")).strip():
            problems.append("Missing actual observation")
        if not item.get("evidence"):
            problems.append("Missing evidence")
        for evidence in item.get("evidence", []):
            try:
                path = validate_evidence(evidence, base)
                if is_image(path):
                    has_image = True
                    has_current |= str(path).casefold() in current_images
                    if str(path).casefold() not in inspected:
                        problems.append(f"Image not recorded as inspected: {path}")
                else:
                    has_other = True
                    if (requirement.get("kind") == "behavior" or requirement.get("requires_click_result")) and path.suffix.lower() == ".json" and path.stat().st_size < 1_000_000:
                        try:
                            document = read_json(path)
                        except ValueError:
                            document = None
                        if isinstance(document, dict) and document.get("kind") == "background-click":
                            try:
                                click_results.append(validate_click_result(document, path, capture, original))
                            except (KeyError, ValueError, OSError) as error:
                                problems.append(f"Click result is unconfirmed: {error}")
            except (ValueError, OSError) as error:
                problems.append(str(error))
        if not has_image:
            problems.append("No visual evidence for this requirement")
        if not has_current:
            problems.append("No current-capture image or hash-verified derivative for this requirement")
        if requirement.get("kind") == "behavior" and not has_other:
            problems.append("Behavior needs additional execution/state-transition evidence")
        if requirement.get("requires_click_result") and not click_results:
            problems.append("Requirement needs a verified click result bound to the current after-click capture")
        machine = machine_results.get(requirement["id"])
        if requirement.get("web_assertion"):
            if not machine or machine.get("type") != requirement["web_assertion"].get("type"):
                problems.append("Missing or mismatched required machine assertion")
            elif machine.get("status") == "fail":
                status = "fail"
                problems.append("Machine assertion failed; an incorrect reviewer pass cannot override it")
            elif machine.get("status") != "pass":
                problems.append("Required machine assertion is unconfirmed")
        if problems and status != "fail":
            status = "uncertain"
        rows.append({"id": requirement["id"], "status": status, "observation": item.get("observation", ""), "problems": problems,
                     **({"machine_result": machine} if machine else {}), **({"click_results": click_results} if click_results else {})})
    status = "fail" if any(r["status"] == "fail" for r in rows) else (
        "uncertain" if reasons or any(r["status"] != "pass" for r in rows) else "pass")
    record = {"status": status, "created_at": now(), "requirements": file_info(args.requirements),
              "review": file_info(args.review), "reasons": reasons, "checks": rows,
              "notice": "Evidence integrity/coverage gate; observations are not independently recognized or authenticated."}
    write_json(args.out, record)
    return record, {"pass": 0, "fail": 2, "uncertain": 3}[status]


def ocr(args):
    if os.name != "nt":
        raise ValueError("Local Windows OCR requires Windows")
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(Path(__file__).with_name("windows_ocr.ps1")), "-ImagePath", str(Path(args.image).resolve())]
    if args.language:
        command.extend(["-Language", args.language])
    result = subprocess.run(command, capture_output=True, timeout=40, creationflags=subprocess.CREATE_NO_WINDOW)
    output = result.stdout.decode("utf-8-sig", errors="replace").strip()
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8-sig", errors="replace").strip() or output)
    record = json.loads(output)
    record["image"] = image_info(args.image)
    record["created_at"] = now()
    write_json(args.out, record)
    return record, 0


def register(args):
    record = capture_record(args.image, "external-image", args.target, note=args.note)
    write_json(Path(args.out) / "capture.json", record)
    return record, 3 if record["status"] == "uncertain" else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("prepare")
    p.add_argument("--image", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--region", action="append", default=[])
    p.add_argument("--tile", type=int, default=1100)
    p.set_defaults(run=prepare)
    p = commands.add_parser("compare")
    p.add_argument("--image", required=True)
    p.add_argument("--reference", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--region")
    p.add_argument("--pixel-threshold", type=int, default=8)
    p.set_defaults(run=compare)
    p = commands.add_parser("gate")
    for option in ("requirements", "review", "out"):
        p.add_argument(f"--{option}", required=True)
    p.set_defaults(run=gate)
    p = commands.add_parser("ocr")
    p.add_argument("--image", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--language")
    p.set_defaults(run=ocr)
    p = commands.add_parser("register")
    for option in ("image", "target", "out"):
        p.add_argument(f"--{option}", required=True)
    p.add_argument("--note", default="")
    p.set_defaults(run=register)
    args = parser.parse_args()
    try:
        result, code = args.run(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    except (ValueError, OSError, KeyError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
