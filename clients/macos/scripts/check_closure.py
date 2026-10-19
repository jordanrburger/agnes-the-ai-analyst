import sys
from importlib.metadata import distributions

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def main():
    site, arch, python_version, root_name, *excluded_names = sys.argv[1:]
    excluded = {canonicalize_name(name) for name in excluded_names}
    root = canonicalize_name(root_name)
    environment = default_environment()
    environment.update(
        {
            "implementation_name": "cpython",
            "implementation_version": python_version,
            "os_name": "posix",
            "platform_machine": arch,
            "platform_python_implementation": "CPython",
            "platform_system": "Darwin",
            "python_full_version": python_version,
            "python_version": ".".join(python_version.split(".")[:2]),
            "sys_platform": "darwin",
        }
    )

    installed = {}
    for distribution in distributions(path=[site]):
        installed[canonicalize_name(distribution.metadata["Name"])] = distribution

    errors = [f"{name} is installed although it is excluded" for name in sorted(excluded & installed.keys())]
    if root not in installed:
        errors.append(f"the root distribution {root} is not installed")

    requested = {name: {""} for name in installed}
    changed = True
    while changed:
        changed = False
        for name, distribution in installed.items():
            for text in distribution.requires or []:
                requirement = Requirement(text)
                target = canonicalize_name(requirement.name)
                for extra in sorted(requested[name]):
                    if requirement.marker and not requirement.marker.evaluate({**environment, "extra": extra}):
                        continue
                    if target in excluded:
                        if name != root:
                            errors.append(f"{name} requires the excluded {target} on {arch}")
                    elif target not in installed:
                        errors.append(f"{name} requires {target}, which is not installed on {arch}")
                    else:
                        for wanted in requirement.extras:
                            wanted = canonicalize_name(wanted)
                            if wanted not in requested[target]:
                                requested[target].add(wanted)
                                changed = True

    if errors:
        sys.exit("dependency closure failed on " + arch + ":\n  " + "\n  ".join(sorted(set(errors))))
    print(f"dependency closure ok: {arch}, {len(installed)} distributions, none requires {', '.join(sorted(excluded))}")


main()
