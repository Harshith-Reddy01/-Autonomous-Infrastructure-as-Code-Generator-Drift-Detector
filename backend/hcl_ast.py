"""HCL parsing, manipulation, and generation."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import hcl2

logger = logging.getLogger(__name__)


def parse_hcl_files(file_paths: list[str]) -> dict[str, Any]:
    combined: dict[str, Any] = {"resource": [], "variable": [], "output": [], "module": [], "data": [], "provider": [], "terraform": []}
    for path in file_paths:
        try:
            with open(path) as f:
                parsed = hcl2.load(f)
                for key in combined:
                    if key in parsed:
                        combined[key].extend(parsed[key])
        except Exception as e:
            logger.warning(f"Failed to parse {path}: {e}")
    return combined


def parse_hcl_string(content: str) -> dict[str, Any]:
    return hcl2.loads(content)


def deduplicate(ast: dict[str, Any]) -> dict[str, Any]:
    seen = set()
    deduped: dict[str, Any] = {"resource": [], "variable": [], "output": [], "module": [], "data": []}
    for resource in ast.get("resource", []):
        for name, blocks in resource.items():
            for block_name, attrs in blocks.items():
                addr = f"{name}.{block_name}"
                if addr not in seen:
                    seen.add(addr)
                    deduped["resource"].append({name: {block_name: attrs}})
    for key in ["variable", "output", "module", "data"]:
        deduped[key] = ast.get(key, [])
    return deduped


def resolve_dependencies(ast: dict[str, Any]) -> dict[str, Any]:
    resources = ast.get("resource", [])
    id_to_block: dict[str, tuple[str, str]] = {}
    for resource in resources:
        for rtype, blocks in resource.items():
            for bname, attrs in blocks.items():
                ext_id = attrs.get("id", [bname])
                if isinstance(ext_id, list):
                    ext_id = ext_id[0]
                id_to_block[str(ext_id)] = (rtype, bname)
    for resource in resources:
        for rtype, blocks in resource.items():
            for bname, attrs in blocks.items():
                refs = _find_references(attrs)
                deps = []
                for ref in refs:
                    if ref in id_to_block and id_to_block[ref] != (rtype, bname):
                        deps.append(f"{id_to_block[ref][0]}.{id_to_block[ref][1]}")
                if deps:
                    attrs["depends_on"] = [{"depends_on": [{"literal": d} for d in deps]}]
    return ast


def _find_references(obj: Any, refs: set | None = None) -> set:
    if refs is None:
        refs = set()
    if isinstance(obj, dict):
        for v in obj.values():
            _find_references(v, refs)
    elif isinstance(obj, list):
        for v in obj:
            _find_references(v, refs)
    elif isinstance(obj, str):
        for match in re.finditer(r'(aws_[a-z_]+\.\w+|google_[a-z_]+\.\w+|azurerm_[a-z_]+\.\w+)', obj):
            refs.add(match.group(1))
    return refs


def extract_modules(ast: dict[str, Any], min_resources: int = 3) -> dict[str, Any]:
    groups: dict[str, list] = {
        "networking": ["aws_vpc", "aws_subnet", "aws_route_table", "aws_internet_gateway", "aws_nat_gateway"],
        "compute": ["aws_instance", "aws_launch_template", "aws_autoscaling_group"],
        "security": ["aws_security_group", "aws_iam_role", "aws_iam_policy"],
        "data": ["aws_db_instance", "aws_s3_bucket", "aws_dynamodb_table"],
        "serverless": ["aws_lambda_function", "aws_api_gateway_rest_api"],
    }
    module_assignments: dict[str, list] = {n: [] for n in groups}
    unassigned: list = []
    for resource in ast.get("resource", []):
        for rtype in resource:
            assigned = False
            for module_name, prefixes in groups.items():
                if any(rtype.startswith(p) for p in prefixes):
                    module_assignments[module_name].append(resource)
                    assigned = True
                    break
            if not assigned:
                unassigned.append(resource)
    new_modules = []
    for module_name, module_resources in module_assignments.items():
        if len(module_resources) >= min_resources:
            new_modules.append({
                "module": [{
                    module_name: {
                        "source": f"./modules/{module_name}",
                        **{f"resource_{i}": r for i, r in enumerate(module_resources)},
                    }
                }]
            })
            for r in module_resources:
                if r in ast["resource"]:
                    ast["resource"].remove(r)
    ast["module"] = new_modules
    return ast


PROMOTE_PATTERNS = [
    (r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}/\d{1,2}$', "cidr_block"),
    (r'^vpc-\w+$', "vpc_id"),
    (r'^subnet-\w+$', "subnet_id"),
    (r'^sg-\w+$', "security_group_id"),
    (r'^ami-[0-9a-f]+$', "ami_id"),
    (r'^t[23]\.\w+$', "instance_type"),
]


def promote_variables(ast: dict[str, Any]) -> dict[str, Any]:
    variables: dict[str, dict] = {}
    for resource in ast.get("resource", []):
        for rtype, blocks in resource.items():
            for bname, attrs in blocks.items():
                _scan_for_promotions(attrs, variables, f"{rtype}.{bname}")
    for var_name, var_config in variables.items():
        ast.setdefault("variable", []).append({var_name: {
            "type": var_config["type"],
            "default": var_config["default"],
            "description": f"Auto-promoted from {var_config['origin']}",
        }})
    return ast


def _scan_for_promotions(obj: Any, variables: dict, origin: str) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ["depends_on", "lifecycle", "tags", "name"]:
                continue
            if isinstance(v, str):
                for pattern, var_type in PROMOTE_PATTERNS:
                    if re.match(pattern, v):
                        var_name = f"{origin.replace('.', '_')}_{k}"
                        if var_name not in variables:
                            variables[var_name] = {"type": var_type, "default": v, "origin": origin}
                        obj[k] = f"${{var.{var_name}}}"
                        break
            elif isinstance(v, (dict, list)):
                _scan_for_promotions(v, variables, origin)


def generate_names(ast: dict[str, Any]) -> dict[str, Any]:
    for resource in ast.get("resource", []):
        for rtype, blocks in resource.items():
            for bname, attrs in blocks.items():
                if bname in ["main", "foo", "bar", "test", "default"]:
                    tags = attrs.get("tags", {})
                    if isinstance(tags, dict) and "Name" in tags:
                        new_name = re.sub(r'[^a-z0-9_]', '_', str(tags["Name"]).lower())[:60]
                        if new_name and new_name != bname:
                            attrs["_suggested_name"] = new_name
    return ast


def write_ordered(ast: dict[str, Any], output_dir: str) -> str:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    main_file = output_path / "main.tf"
    with open(main_file, "w") as f:
        f.write("# Auto-generated by IaC Drift Detector\n")
        f.write("# Do not edit manually\n\n")
        for section in ["terraform", "provider", "variable", "data"]:
            if section in ast and ast[section]:
                f.write(f"# === {section} ===\n")
                for block in ast[section]:
                    f.write(_dump_hcl({section: block}))
                f.write("\n")
        if "resource" in ast and ast["resource"]:
            f.write("# === resources (dependency-ordered) ===\n")
            sorted_resources = _topological_sort_resources(ast["resource"])
            for block in sorted_resources:
                f.write(_dump_hcl({"resource": block}))
            f.write("\n")
        for section in ["module", "output"]:
            if section in ast and ast[section]:
                f.write(f"# === {section} ===\n")
                for block in ast[section]:
                    f.write(_dump_hcl({section: block}))
    return str(main_file)


def _topological_sort_resources(resources: list[dict]) -> list[dict]:
    no_deps = [r for r in resources if not any("depends_on" in b for blocks in r.values() for b in blocks.values())]
    with_deps = [r for r in resources if r not in no_deps]
    return no_deps + with_deps


def _dump_hcl(obj: dict) -> str:
    lines = []
    for key, value in obj.items():
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    for sub_key, sub_val in item.items():
                        lines.append(f"{key} \"{sub_key}\" {{")
                        lines.append(_dump_block(sub_val, indent=2))
                        lines.append("}")
    return "\n".join(lines) + "\n"


def _dump_block(obj: Any, indent: int = 0) -> str:
    spaces = " " * indent
    lines = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (str, int, float, bool)):
                lines.append(f"{spaces}{k} = {_hcl_value(v)}")
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                for item in v:
                    lines.append(f"{spaces}{k} {{")
                    lines.append(_dump_block(item, indent + 2))
                    lines.append(f"{spaces}}}")
            elif isinstance(v, list):
                lines.append(f"{spaces}{k} = [{', '.join(_hcl_value(x) for x in v)}]")
            elif isinstance(v, dict):
                lines.append(f"{spaces}{k} {{")
                lines.append(_dump_block(v, indent + 2))
                lines.append(f"{spaces}}}")
    return "\n".join(lines)


def _hcl_value(v: Any) -> str:
    if isinstance(v, str):
        return f'"{v}"'
    elif isinstance(v, bool):
        return "true" if v else "false"
    return str(v)
