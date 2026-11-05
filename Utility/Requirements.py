"""
Check of the installed packages at startup (before the GUI is imported): a missing or broken package gives a clear
message (console and a Windows message box) with the command to install it, instead of a traceback.

Only the standard library is used here, the check must work even if PyQt6 is missing.
The packages and versions are read from requirements.txt.

Test: python -m Utility.Requirements
"""

import importlib
import re
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

REQUIREMENTS_FILE = Path(__file__).resolve().parent.parent / 'requirements.txt'

# module that is imported to check a package (pip name -> module), the default is the pip name
IMPORT_NAMES = {
    'pyqt6': 'PyQt6.QtWidgets',
    'pyserial': 'serial',
}

# packages imported first (main.py imports duckdb before PyQt6, "the hero we needed"), the rest in file order
IMPORT_FIRST = ('duckdb',)

# optional packages: missing ones only disable a part of the program
OPTIONAL = {
    'harvesters': ('harvesters.core', 'Camera panel with the GenTL producer (Spinnaker)'),
}

REQUIREMENT_PATTERN = re.compile(r'^\s*([A-Za-z0-9_.\-]+)\s*(.*?)\s*$')
SPECIFIER_PATTERN = re.compile(r'^(>=|<=|==|!=|>|<|~=)\s*([0-9][0-9A-Za-z.\-+]*)$')


@dataclass
class Requirement:
    """Package of requirements.txt with its version specifiers"""
    name: str
    specifiers: list[tuple[str, str]]
    module: str


@dataclass
class Problem:
    """
    Problem of a package

    :param name: pip name of the package
    :param kind: 'missing', 'broken' or 'version'
    :param text: description
    :param required: the program cannot start without the package
    """
    name: str
    kind: str
    text: str
    required: bool = True


def parseRequirements(text: str) -> list[Requirement]:
    """Packages and version specifiers of a requirements.txt (comments and options are skipped)"""

    requirements = []
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if not line or line.startswith('-'):
            continue
        line = line.split(';', 1)[0]
        match = REQUIREMENT_PATTERN.match(line)
        if match is None:
            continue
        name, rest = match.groups()
        specifiers = []
        for part in filter(None, (p.strip() for p in rest.split(','))):
            specifier = SPECIFIER_PATTERN.match(part)
            if specifier is not None:
                specifiers.append(specifier.groups())
        requirements.append(Requirement(name, specifiers, IMPORT_NAMES.get(name.lower(), name)))
    return requirements


def versionTuple(version: str) -> tuple[int, ...]:
    """Numeric part of a version ("1.26.4" -> (1, 26, 4), "2.0.0rc1" -> (2, 0, 0))"""

    numbers = []
    for part in version.split('.'):
        match = re.match(r'\d+', part)
        if match is None:
            break
        numbers.append(int(match.group(0)))
    return tuple(numbers)


def fulfills(version: str, operator: str, wanted: str) -> bool:
    """True if version fulfills the specifier (operator, wanted)"""

    a, b = versionTuple(version), versionTuple(wanted)
    if operator == '~=':
        # compatible release: ~=1.4.2 means >=1.4.2 and 1.4.*
        return fulfills(version, '>=', wanted) and a[:len(b) - 1] == b[:len(b) - 1]
    length = max(len(a), len(b))
    a, b = a + (0,) * (length - len(a)), b + (0,) * (length - len(b))
    if operator == '==':
        return a == b
    return {'>=': a >= b, '<=': a <= b, '>': a > b, '<': a < b, '!=': a != b}[operator]


def installedVersion(name: str) -> str | None:
    """Version of an installed distribution or None"""

    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def tryImport(module: str) -> Exception | None:
    """Imports the module, returns the exception if it fails"""

    try:
        importlib.import_module(module)
    except Exception as error:  # broken installations raise all kinds of errors (DLL load failed, AttributeError, ...)
        return error
    return None


def checkPackages(requirements: list[Requirement] | None = None, optional: dict | None = None) -> list[Problem]:
    """Checks the packages of requirements.txt and the optional packages, returns the problems found"""

    if requirements is None:
        requirements = parseRequirements(REQUIREMENTS_FILE.read_text(encoding='utf-8')) if REQUIREMENTS_FILE.exists() else []
    optional = OPTIONAL if optional is None else optional

    problems = []
    requirements = sorted(requirements, key=lambda r: r.name.lower() not in IMPORT_FIRST)
    for requirement in requirements:
        version = installedVersion(requirement.name)
        error = tryImport(requirement.module)
        if error is not None:
            if version is None or isinstance(error, ModuleNotFoundError) and error.name == requirement.module.split('.')[0]:
                problems.append(Problem(requirement.name, 'missing', f'{requirement.name} is not installed'))
            else:
                problems.append(Problem(requirement.name, 'broken', f'{requirement.name} {version} is installed, but cannot be imported: {type(error).__name__}: {error}'))
            continue
        if version is None:
            continue
        failed = [f'{op}{wanted}' for op, wanted in requirement.specifiers if not fulfills(version, op, wanted)]
        if failed:
            problems.append(Problem(requirement.name, 'version', f'{requirement.name} {version} is installed, needed is {",".join(failed)}', required=False))

    for name, (module, purpose) in optional.items():
        error = tryImport(module)
        if error is not None:
            kind = 'missing' if installedVersion(name) is None else 'broken'
            problems.append(Problem(name, kind, f'{name} (optional, {purpose}): {"not installed" if kind == "missing" else f"{type(error).__name__}: {error}"}', required=False))
    return problems


def installCommand(problems: list[Problem]) -> str:
    """pip command that installs/repairs the packages of the problems"""

    names = []
    requirements = {r.name: r for r in parseRequirements(REQUIREMENTS_FILE.read_text(encoding='utf-8'))} if REQUIREMENTS_FILE.exists() else {}
    for problem in problems:
        requirement = requirements.get(problem.name)
        spec = ','.join(op + wanted for op, wanted in requirement.specifiers) if requirement is not None else ''
        names.append(f'"{problem.name}{spec}"')
    if not names:
        return ''
    reinstall = ' --force-reinstall' if any(p.kind == 'broken' for p in problems) else ''
    return f'"{sys.executable}" -m pip install{reinstall} {" ".join(names)}'


def report(problems: list[Problem], message_box: bool = True) -> bool:
    """
    Prints the problems (and shows a Windows message box if a required package is missing or broken)

    :returns: True if the program can start
    """

    fatal = [p for p in problems if p.required]
    if not problems:
        return True
    lines = [p.text for p in problems]
    if fatal:
        text = 'Ion Commander cannot start, a required package is missing or broken:\n\n' + '\n'.join(f'- {p.text}' for p in fatal)
        text += f'\n\nInstall it with:\n{installCommand(fatal)}'
        rest = [p for p in problems if not p.required]
        if rest:
            text += '\n\nAlso:\n' + '\n'.join(f'- {p.text}' for p in rest)
        print(text, file=sys.stderr)
        if message_box and sys.platform == 'win32':
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(None, text, 'Ion Commander: missing package', 0x10)
            except Exception:
                pass
        return False
    print('Package warnings (the program starts anyway):\n' + '\n'.join(f'- {line}' for line in lines), file=sys.stderr)
    return True


def main():
    problems = checkPackages()
    for problem in problems:
        print(f'{problem.kind:8s} required={problem.required}: {problem.text}')
    print('install command:', installCommand(problems) or '-')
    print('OK' if not problems else f'{len(problems)} problem(s)')


if __name__ == '__main__':
    main()
