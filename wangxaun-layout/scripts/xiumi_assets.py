"""Match a local upload batch against observed Xiumi image URLs."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


SIZE_MARKER = re.compile(r"-sz_(\d+)(?=[._/-]|$)")


def image_path(url):
    if isinstance(url, str):
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and parts.netloc:
            return parts.path
    raise ValueError("图库地址必须是完整的 HTTP 或 HTTPS URL")


def url_list(observed, key):
    urls = observed.get(key, [])
    if not isinstance(urls, list):
        raise ValueError(f"{key} 必须是 URL 数组")
    for url in urls:
        image_path(url)
    return set(urls)


def match_assets(files, observed):
    if not isinstance(observed, dict):
        raise ValueError("上传观察记录必须是 JSON 对象")
    paths = [file.resolve(strict=True) for file in files]
    if len(set(paths)) != len(paths) or any(not path.is_file() for path in paths):
        raise ValueError("请逐项提供不同的本地图片文件")
    sizes = {path: path.stat().st_size for path in paths}
    receipts = defaultdict(set)
    rows = observed.get("receipts", [])
    if not isinstance(rows, list):
        raise ValueError("receipts 必须是逐图回执数组")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("file"), str):
            raise ValueError("逐图回执需要 file 和 url 字段")
        path = Path(row["file"]).resolve()
        url = row.get("url")
        image_path(url)
        if path not in sizes:
            raise ValueError(f"逐图回执引用了批次外文件：{path}")
        receipts[path].add(url)

    if ("before" in observed) != ("after" in observed):
        raise ValueError("按批次匹配大小需要同时提供 before 和 after")
    before = url_list(observed, "before")
    after = url_list(observed, "after")
    received_urls = {url for urls in receipts.values() for url in urls}
    candidates = defaultdict(list)
    for url in sorted(after - before - received_urls):
        marker = SIZE_MARKER.search(image_path(url))
        if marker:
            candidates[int(marker[1])].append(url)
    unassigned_sizes = Counter(size for path, size in sizes.items() if path not in receipts)

    results = []
    for path, size in sizes.items():
        urls = sorted(receipts[path]) if path in receipts else candidates[size]
        item = {"file": str(path), "bytes": size}
        if len(urls) == 1 and path in receipts:
            item.update(status="matched", method="receipt", url=urls[0])
        elif len(urls) == 1 and unassigned_sizes[size] == 1:
            item.update(status="matched", method="batch_unique_size", url=urls[0])
        elif urls:
            item.update(status="ambiguous", candidates=urls)
        else:
            item.update(status="unconfirmed")
        results.append(item)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observed", type=Path, help="JSON containing receipts, before and/or after")
    parser.add_argument("files", type=Path, nargs="+", help="Every local file in the upload batch")
    args = parser.parse_args()
    try:
        observed = json.loads(args.observed.read_text(encoding="utf-8-sig"))
        matches = match_assets(args.files, observed)
        print(json.dumps(matches, ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
