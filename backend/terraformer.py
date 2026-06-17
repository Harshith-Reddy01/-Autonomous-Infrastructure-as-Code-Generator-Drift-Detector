"""Terraformer subprocess wrapper for bulk reverse-engineering."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from config import settings
from db import CloudProvider

logger = logging.getLogger(__name__)


class TerraformerError(Exception):
    pass


async def run_terraformer(
    provider: CloudProvider,
    resources: list[str],
    regions: list[str],
    output_dir: str,
    profile: str | None = None,
    role_arn: str | None = None,
) -> dict[str, Any]:
    import os
    if not Path(settings.terraformer_bin).exists():
        raise TerraformerError(f"Terraformer not found at {settings.terraformer_bin}")
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    cmd = [settings.terraformer_bin, "import", provider.value]
    for region in regions:
        cmd += ["-r", region]
    for resource in resources:
        cmd += ["--", resource]
    if provider == CloudProvider.AWS:
        if profile:
            cmd += ["--profile", profile]
        if role_arn:
            cmd += ["--assume-role", role_arn]
        endpoint = os.getenv("AWS_ENDPOINT_URL")
        if endpoint:
            cmd += ["--endpoint", endpoint]
    cmd += ["-o", output_dir]
    logger.info(f"Running Terraformer: {' '.join(cmd)}")
    start = asyncio.get_event_loop().time()
    try:
        process = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()
    except FileNotFoundError:
        raise TerraformerError(f"terraformer binary not executable at {settings.terraformer_bin}")
    duration = asyncio.get_event_loop().time() - start
    if process.returncode != 0:
        raise TerraformerError(f"Terraformer failed: {stderr.decode()[:500]}")
    output_path = Path(output_dir)
    files = [str(p) for p in output_path.rglob("*.tf")]
    return {
        "output_dir": output_dir,
        "files": files,
        "resource_count": len(files),
        "duration": duration,
    }


async def post_process_terraform(output_dir: str) -> dict[str, Any]:
    from hcl_ast import parse_hcl_files, deduplicate, resolve_dependencies, extract_modules, promote_variables, generate_names, write_ordered
    hcl_files = list(Path(output_dir).rglob("*.tf"))
    if not hcl_files:
        return {"status": "no_files", "files_processed": 0}
    parsed = parse_hcl_files([str(f) for f in hcl_files])
    deduped = deduplicate(parsed)
    with_deps = resolve_dependencies(deduped)
    modules = extract_modules(with_deps)
    with_vars = promote_variables(modules)
    named = generate_names(with_vars)
    output_file = write_ordered(named, output_dir)
    validation = await validate_terraform(output_dir)
    return {
        "status": "success",
        "files_processed": len(hcl_files),
        "modules_extracted": len(modules),
        "variables_promoted": sum(1 for _ in with_vars.get("variable", [])),
        "main_file": output_file,
        "validation": validation,
    }


async def validate_terraform(directory: str) -> dict[str, Any]:
    import json
    cmd_validate = [settings.terraform_bin, "validate", "-json"]
    cmd_init = [settings.terraform_bin, "init", "-backend=false", "-input=false"]
    try:
        process = await asyncio.create_subprocess_exec(*cmd_init, cwd=directory, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        await asyncio.wait_for(process.communicate(), timeout=120)
    except Exception:
        return {"valid": False, "error": "terraform init failed"}
    try:
        process = await asyncio.create_subprocess_exec(*cmd_validate, cwd=directory, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=60)
        return json.loads(stdout.decode())
    except Exception as e:
        return {"valid": False, "error": str(e)[:200]}
