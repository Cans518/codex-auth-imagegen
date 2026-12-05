import argparse
import json
import sys


DEFAULT_OUTPUT_PATH = "output/imagegen/output.png"
ALLOWED_QUALITIES = {"low", "medium", "high", "auto"}
VALIDATIONS = []


def _die(message, code=1):
    print(f"Error: {message}", file=sys.stderr)
    raise SystemExit(code)


def _validate_model(model):
    if not model.startswith("gpt-image-"):
        _die("model must be a GPT Image model")


def _validate_size(size, model):
    VALIDATIONS.append((size, model))


def _validate_quality(quality):
    if quality not in ALLOWED_QUALITIES:
        _die("quality must be one of low, medium, high, or auto.")


def _normalize_output_format(fmt):
    if not fmt:
        return "png"
    fmt = fmt.lower()
    if fmt not in {"png", "jpeg", "jpg", "webp"}:
        _die("output-format must be png, jpeg, jpg, or webp.")
    return "jpeg" if fmt == "jpg" else fmt


def _print_request(payload):
    print(json.dumps(payload, sort_keys=True))


def _ensure_api_key(dry_run):
    raise RuntimeError("unpatched credential check")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command")
    parser.add_argument("--model", default="gpt-image-2")
    parser.add_argument("--size", default="auto")
    parser.add_argument("--quality", default="medium")
    parser.add_argument("--output-format")
    parser.add_argument("--n", type=int, default=1)
    parser.add_argument("--out", default=DEFAULT_OUTPUT_PATH)
    args, _ = parser.parse_known_args()
    _validate_model(args.model)
    _validate_size(args.size, args.model)
    _validate_quality(args.quality)
    output_format = _normalize_output_format(args.output_format)
    _ensure_api_key("--dry-run" in sys.argv)
    _print_request({
        "command": args.command,
        "model": args.model,
        "size": args.size,
        "quality": args.quality,
        "output_format": output_format,
        "n": args.n,
        "out": args.out,
        "validations": VALIDATIONS,
    })
    print("fake-imagegen-main")
    return 0
