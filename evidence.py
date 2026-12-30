"""Read-only observations. No package installation, provider apply or agent calls."""

import json
import os
from pathlib import Path
import re
import subprocess
import tomllib


def output(*args):
    try:
        return subprocess.run(args, cwd=Path.home(), capture_output=True, text=True,
                              env={**os.environ, "LC_ALL": "C"}, timeout=8).stdout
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
    for item in items:
        if (not isinstance(item, dict) or set(item) - {"resource", "profile", "package"}
                or not re.fullmatch(r"[\w.-]{1,64}", item.get("profile", ""))
                or not re.fullmatch(r"[a-z][a-z0-9-]{0,49}:[\w./~@:+-]{1,240}", item.get("resource", ""))
                or ("package" in item and not re.fullmatch(r"[a-z0-9@_+][a-z0-9@_.+-]{0,99}", item["package"]))):
            raise ValueError("Expected a mise resource, profile and optional package")
    return items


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
        profile = match[1] or "shared"
        try:
            with path.open("rb") as stream:
                seen[profile] = tomllib.load(stream)
        except (ValueError, OSError):
            seen[profile] = None
    return seen


def providers(entry):
    """Suggestions only: require both a declared resource and local ownership evidence."""
    candidates = []
    directory = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "omarchy/plugins"
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "mise-pkgbuild"
    targets = [Path(t).expanduser() for t in entry["fix"]["targets"] if t.startswith(("/", "~/"))]
    owned = set(output("pacman", "-Qqo", "--", *map(str, targets)).splitlines()) if targets else set()
    plugins = {directory / path.relative_to(directory).parts[0] for path in targets
               if path.is_relative_to(directory) and len(path.relative_to(directory).parts) > 1}
    origins = set()
    for folder in plugins:
        url = output("git", "config", "--no-includes", "--file", str(folder / ".git/config"), "remote.origin.url")
        match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+)", url.strip())
        if match:
            origins.add(match[1].removesuffix(".git").lower())
    for profile, config in (configs() or {}).items():
        if not config:
            continue
        for key in config.get("bootstrap", {}).get("packages", {}):
            provider, _, repo = key.partition(":")
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
                continue
            item = {"profile": profile, "resource": key}
            if provider == "omarchy-plugin" and repo.lower() in origins:
                candidates.append(item)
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


def declarations(items):
    seen = configs() if items else None
    if seen is None:
        return {}
    results = {}
    for item in items:
        scope, key = item["profile"], item["resource"]
        label = scope + ":" + key
        if scope not in seen:
            results[label] = "inactive"
            continue
        config = seen[scope]
        if config is None:
            continue
        bootstrap = config.get("bootstrap", {})
        provider, name = key.split(":", 1)
        if provider == "dotfiles":
            declared = name in config.get("dotfiles", {})
        elif provider == "settings":
            value = bootstrap.get("settings", {})
            for segment in name.split("."):
                value = value.get(segment) if isinstance(value, dict) else None
            declared = value is not None
        else:
            declared = key in bootstrap.get("packages", {})
        results[label] = "declared" if declared else "absent"
    return results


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
