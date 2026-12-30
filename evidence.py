"""Read-only observations. No package installation, provider apply or agent calls."""

import json
import os
from pathlib import Path
import re
import subprocess
import tomllib


def output(*args, timeout=8):
    try:
        return subprocess.run(args, cwd=Path.home(), capture_output=True, text=True,
                              env={**os.environ, "LC_ALL": "C"}, timeout=timeout).stdout
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return ""


def packages(names):
    """Use existing sync databases only. First repository wins, as in pacman."""
    available, running = {}, {}
    if not names:
        return available, running
    info = output("pacman", "-Si", "--", *sorted(names))
    for name, version in re.findall(r"^Name +: (\S+)\nVersion +: (\S+)", info, re.M):
        if name in names and re.fullmatch(r"[\w.:+~-]{1,120}", version):
            available.setdefault(name, version)
    if "hyprland" in names:
        try:
            version = json.loads(output("hyprctl", "version", "-j")).get("version")
            if isinstance(version, str) and re.fullmatch(r"[0-9][\w.+~-]{0,99}", version):
                running["hyprland"] = version
        except (ValueError, AttributeError):
            pass
    kernel = os.uname().release
    if any(name.startswith("linux") for name in names):
        try:
            name = (Path("/usr/lib/modules") / kernel / "pkgbase").read_text().strip()
            if name in names:
                running[name] = kernel
        except OSError:
            pass
    return available, running


def persistence(items):
    if not isinstance(items, list) or len(items) > 20:
        raise ValueError("Expected up to 20 mise resources")
    resources = []
    for item in items:
        if (not isinstance(item, dict) or set(item) - {"resource", "profile", "package"}
                or not re.fullmatch(r"[a-z][a-z0-9-]{0,49}:[\w./~@:+-]{1,240}", item.get("resource", ""))
                or ("package" in item and not re.fullmatch(r"[a-z0-9@_+][a-z0-9@_.+-]{0,99}", item["package"]))):
            raise ValueError("Expected a mise resource and optional package")
        # Older registries recorded the config name alongside the resource.
        resource = {key: value for key, value in item.items() if key != "profile"}
        if resource not in resources:
            resources.append(resource)
    return resources


def configs():
    """Inspect only selected global mise files. Never load the bar plugin or run bootstrap."""
    try:
        paths = json.loads(output("mise", "config", "ls", "--json"))
        if not isinstance(paths, list):
            return None
        active = {str(Path(p["path"]).expanduser()) for p in paths if isinstance(p, dict) and p.get("path")}
    except (ValueError, TypeError):
        return None
    directory = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "mise"
    seen = {}
    for source in active:
        path = Path(source)
        match = re.fullmatch(r"config(?:\.([\w.-]+))?\.toml", path.name)
        if path.parent != directory or not match:
            continue
        try:
            with path.open("rb") as stream:
                seen[source] = tomllib.load(stream)
        except (ValueError, OSError):
            seen[source] = None
    return seen


def providers(entry):
    """Suggestions only: require both a declared resource and local ownership evidence."""
    candidates = []
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "mise-pkgbuild"
    targets = [Path(t).expanduser() for t in entry["fix"]["targets"] if t.startswith(("/", "~/"))]
    owned = set(output("pacman", "-Qqo", "--", *map(str, targets)).splitlines()) if targets else set()
    for config in (configs() or {}).values():
        if not config:
            continue
        for key in config.get("bootstrap", {}).get("packages", {}):
            provider, _, repo = key.partition(":")
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
                continue
            item = {"resource": key}
            if provider == "pkgbuild":
                try:
                    receipt = state / ("github.com_" + repo.lower().replace("/", "_"))
                    with receipt.open() as stream:
                        lines = stream.read(4096).splitlines()
                except (OSError, UnicodeError):
                    continue
                if lines and re.fullmatch(r"[0-9a-f]{40}", lines[0]):
                    candidates.extend({**item, "package": name} for name in lines[1:] if name in owned)
    return persistence(candidates)


def declares(config, key):
    bootstrap = config.get("bootstrap", {})
    provider, name = key.split(":", 1)
    if provider == "dotfiles":
        return name in config.get("dotfiles", {})
    if provider == "settings":
        value = bootstrap.get("settings", {})
        for segment in name.split("."):
            value = value.get(segment) if isinstance(value, dict) else None
        return value is not None
    return key in bootstrap.get("packages", {})


def declarations(items):
    seen = configs() if items else None
    if not seen:
        return {}
    results = {}
    for item in items:
        key = item["resource"]
        if any(declares(config, key) for config in seen.values() if config is not None):
            results[key] = "declared"
        elif None not in seen.values():
            results[key] = "absent"
    return results


def package_states(resources):
    """One read-only query per poll. Providers may report an outdated build as missing."""
    if not resources:
        return {}
    try:
        report = json.loads(output("mise", "bootstrap", "packages", "status", "--json", timeout=30))
    except ValueError:
        return {}
    if not isinstance(report, dict):
        return {}
    states = {}
    for provider, group in report.items():
        if not isinstance(group, dict) or group.get("available") is not True or not isinstance(group.get("packages"), list):
            continue
        for item in group["packages"]:
            if not isinstance(item, dict) or item.get("desired_state") != "present":
                continue
            key = f"{provider}:{item.get('package')}"
            if key in resources and item.get("state") in ("installed", "missing", "outdated"):
                states[key] = item["state"]
    return states


def release(graphql, owner, repo, merge):
    """Prove reachability, not just that publication followed the merge."""
    if not re.fullmatch(r"[0-9a-f]{40}", merge):
        return None
    query = """query($owner:String!, $repo:String!){
      repository(owner:$owner,name:$repo){
        releases(first:10,orderBy:{field:CREATED_AT,direction:DESC}){
          nodes{tagName isDraft isPrerelease publishedAt}
        }
      }
    }"""
    args = {"owner": owner, "repo": repo}
    response = graphql(query, args)
    nodes = ((response.get("repository") or {}).get("releases") or {}).get("nodes") or []
    tags = [n["tagName"] for n in nodes[:10] if n and n.get("publishedAt") and
            not n.get("isDraft") and not n.get("isPrerelease")
            and re.fullmatch(r"[a-zA-Z0-9][\w./+-]{0,99}", n.get("tagName", ""))]
    if not tags:
        return None
    fields = [f't{i}:ref(qualifiedName:"refs/tags/{tag}"){{compare(headRef:$merge){{status}}}}'
              for i, tag in enumerate(tags)]
    response = graphql("query($owner:String!, $repo:String!, $merge:String!){"
                       "repository(owner:$owner,name:$repo){" + " ".join(fields) + "}}",
                       {**args, "merge": merge})
    repository = response.get("repository") or {}
    for i in reversed(range(len(tags))):
        comparison = (repository.get(f"t{i}") or {}).get("compare") or {}
        if comparison.get("status") in ("BEHIND", "IDENTICAL"):
            return tags[i]
    return None
