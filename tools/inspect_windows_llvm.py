#!/usr/bin/env python3
"""Read the shipped LLVM PE sections and exports for a retained fault RVA."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct


def inspect(path, target):
    data = path.read_bytes()
    if data[:2] != b"MZ":
        raise ValueError("Expected a Windows PE image")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Invalid PE signature")
    machine, count, timestamp, _, _, optional_size, flags = struct.unpack_from("<HHIIIHH", data, pe + 4)
    optional = pe + 24
    if struct.unpack_from("<H", data, optional)[0] != 0x20B or machine != 0x8664:
        raise ValueError("The preserved runtime must contain an x64 PE32+ LLVM image")
    image_base = struct.unpack_from("<Q", data, optional + 24)[0]
    image_size, headers_size = struct.unpack_from("<II", data, optional + 56)
    sections = []
    for index in range(count):
        start = optional + optional_size + index * 40
        name = data[start:start + 8].split(b"\0", 1)[0].decode("ascii")
        virtual_size, rva, raw_size, raw_offset = struct.unpack_from("<IIII", data, start + 8)
        characteristics = struct.unpack_from("<I", data, start + 36)[0]
        sections.append({"name": name, "rva": rva, "virtual_bytes": virtual_size,
                         "raw_offset": raw_offset, "raw_bytes": raw_size,
                         "characteristics": hex(characteristics),
                         "executable": bool(characteristics & 0x20000000),
                         "readable": bool(characteristics & 0x40000000),
                         "writable": bool(characteristics & 0x80000000)})

    def offset(rva, size=1):
        if rva < headers_size and rva + size <= len(data):
            return rva
        for section in sections:
            relative = rva - section["rva"]
            if 0 <= relative and relative + size <= section["raw_bytes"]:
                result = section["raw_offset"] + relative
                if result + size <= len(data):
                    return result
        raise ValueError("RVA does not have the requested bytes in the image file: " + hex(rva))

    export_rva, export_size = struct.unpack_from("<II", data, optional + 112)
    exports = []
    if export_rva:
        values = struct.unpack_from("<IIHHIIIIIII", data, offset(export_rva, 40))
        ordinal_base, functions, names, function_table, name_table, ordinal_table = values[5:]
        for index in range(names):
            name_rva = struct.unpack_from("<I", data, offset(name_table + index * 4, 4))[0]
            name_offset = offset(name_rva)
            end = data.find(b"\0", name_offset, min(len(data), name_offset + 4096))
            if end < 0:
                raise ValueError("Invalid export name")
            name = data[name_offset:end].decode("ascii")
            ordinal = struct.unpack_from("<H", data, offset(ordinal_table + index * 2, 2))[0]
            if ordinal >= functions:
                raise ValueError("Export ordinal outside its function table")
            rva = struct.unpack_from("<I", data, offset(function_table + ordinal * 4, 4))[0]
            exports.append({"name": name, "ordinal": ordinal_base + ordinal, "rva": hex(rva),
                            "delta_from_target": rva - target,
                            "forwarded": export_rva <= rva < export_rva + export_size})
    section = next((item for item in sections
                    if item["rva"] <= target < item["rva"] + max(item["virtual_bytes"], item["raw_bytes"])), None)
    if section is None:
        raise ValueError("Fault RVA is outside the PE sections")
    target_offset = offset(target, 32)
    return {"schema_version": 1, "scope": "Read-only PE metadata; nearby exports are not proof of a function's ownership",
            "path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "machine": hex(machine), "image_base": hex(image_base), "image_bytes": image_size,
            "coff_timestamp": timestamp, "characteristics": hex(flags), "sections": sections,
            "target_rva": hex(target), "target_section": section, "target_bytes_hex": data[target_offset:target_offset + 32].hex(),
            "named_exports": len(exports), "nearest_exports": sorted(exports, key=lambda item: abs(item["delta_from_target"]))[:12]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dll", type=Path, required=True)
    parser.add_argument("--target-rva", type=lambda value: int(value, 0), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = inspect(args.dll.resolve(), args.target_rva)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"llvm_sha256": report["sha256"], "target_rva": report["target_rva"],
                      "section": report["target_section"]["name"], "executable": report["target_section"]["executable"]}))


if __name__ == "__main__":
    main()
