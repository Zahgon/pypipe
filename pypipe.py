#!/usr/bin/env python
"""
pypipe.py

Copyright 2023 bugen

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""
import argparse
import ast
import atexit
import importlib.util
import re
import shutil
import signal
import subprocess
import sys
from os import chmod, environ

__version__ = "0.4.1"


INDENT = " " * 4

FIELD_TYPE_TMPL = {
    "i": r"int({})",
    "f": r"float({})",
    "b": r"bool({})",
    "j": r"json.loads({})",
}

TEMPLATE_LINE = r"""
{imp}

{pre}

for i, line in enumerate(sys.stdin, 1):
    line = line.rstrip("\r\n")
    l = line  # ABBREV
{loop_head}
{loop_filter}
{main}

{post}
"""

TEMPLATE_REC = r"""
{imp}

{prepre}
{pre}

for i, line in enumerate(sys.stdin, 1):
    line = line.rstrip("\r\n")
    {parse_line}
    r = rec  # ABBREV
{loop_head}
{loop_filter}
{main}

{post}
"""

TEMPLATE_CSV = r"""
{imp}

def _write(*args, writer=None):
    if len(args) == 1 and isinstance(args[0], (list, tuple)):
        writer.writerow(args[0])
    else:
        writer.writerow(args)


reader = csv.reader(sys.stdin, {reader_opts})
writer = csv.writer(sys.stdout, {writer_opts})
_w = writer.writerow   # ABBREV
{prepre}
{pre}

for i, rec in enumerate(reader, 1):
    r = rec  # ABBREV
{loop_head}
{loop_filter}
{main}

{post}
"""

TEMPLATE_TEXT = r"""
{imp}

{pre}

text = sys.stdin.read()
{pre_main}
{main}

{post}
"""

TEMPLATE_FILE = r"""
{imp}

def _open(path):
    if path.suffix == '.gz':
        return gzip.open(path, '{mode}')
    else:
        return open(path, '{mode}')

{pre}

for i, line in enumerate(sys.stdin, 1):
    path = Path(line.rstrip('\r\n'))
    with _open(path) as file:
        text = file.read()
{loop_head}
{loop_filter}
{main}

{post}
"""

PRINT_FUNC = r"""
def _print(*args, sep='{sep}'):
    if len(args) == 1 and isinstance(args[0], (list, tuple)):
        print(sep.join(str(v) for v in args[0]))
    else:
        print(sep.join(str(v) for v in args))
"""

PRINT_FUNC_JSON = r"""
def _print(*args, sep='{sep}'):
    print(sep.join(json.dumps(v) for v in args))
"""

PRINT_FUNC_NATIVE = r"_print = partial(print, sep='{sep}')"

FORMAT_PRINT_FUNC = {
    "default": PRINT_FUNC, "d": PRINT_FUNC,
    "json": PRINT_FUNC_JSON, "j": PRINT_FUNC_JSON,
    "native": PRINT_FUNC_NATIVE, "n": PRINT_FUNC_NATIVE,
}

CONVERT_FUNC = r"""
PATTERN_NUMERIC = re.compile(r'^[\d.-]+$')
CONV_DIC = {"true": True, "false": False, "none": None, "null": None}

def _deserialize(val, funcs):
    for func in funcs:
        try:
            return func(val)
        except:
            continue
    return val

def _convert(val):
    lower = val.lower()
    if lower in CONV_DIC:
        return CONV_DIC[lower]
    elif PATTERN_NUMERIC.match(val):
        return _deserialize(val, [int, float])
    elif val.startswith(('{', '[', '(')):
        return _deserialize(val, [json.loads, eval])
    return val
"""

COUNTER_POST = r"""
for v, c in counter.most_common():
    v = "\t".join(str(x) for x in v) if isinstance(v, (list, set, tuple)) else v
    print(f"{v}\t{c}")
""".lstrip()


VIEW_TMPL = r"""
CLEAR = '\033[0m'
GREEN = '\033[32m'
CYAN = '\033[36m'
BOLD = '\033[1m'

def color(s, color_code=CYAN, bold=False):
    if color_code is None:
        return s
    return f"{BOLD}{color_code}{s}{CLEAR}" if bold else f"{color_code}{s}{CLEAR}"

nocolor = partial(color, color_code=None)
cyan = partial(color, color_code=CYAN)
green = partial(color, color_code=GREEN)

class Viewer:

    def __init__(self, colored=True):
        self.num = 1
        self.color1, self.color2 = (cyan, green) if colored else (nocolor, nocolor)

    def wlen(self, w):
        return sum(2 if east_asian_width(c) in "FWA" else 1 for c in w)

    def ljust(self, w, length):
        return w + " " * max(length - self.wlen(w), 0)

    def format(self, val):
        if isinstance(val, (dict, list, tuple, set)):
            return pformat(val, indent=1, width=120)
        return str(val)

    def _view(self, vals):
        num_width = len(str(len(vals)))
        tmpl = rf"{{0:<{num_width}}}  {{1}}"
        for i, val in enumerate(vals, 1):
            for j, line in enumerate(self.format(val).split("\n")):
                if j == 0:
                    print(tmpl.format(i, self.color2(line)))
                else:
                    print(tmpl.format('.', self.color2(line)))

    def _view_with_headers(self, vals, headers):
        num_width = len(str(len(vals)))
        header_width = max(self.wlen(h) for h in headers)
        tmpl = rf"{{0:<{num_width}}} | {{1}} | {{2}}"
        for i, (header, val) in enumerate(zip(headers, vals), 1):
            for j, line in enumerate(self.format(val).split("\n")):
                if j == 0:
                    print(tmpl.format(i, self.ljust(header, header_width), self.color2(line)))
                else:
                    print(tmpl.format('', self.ljust('', header_width), self.color2(line)))

    def view(self, *args, recnum=None, headers=None):
        print(self.color1(f'[Record {recnum or self.num}]', bold=True))
        vals = args[0] if len(args) == 1 and isinstance(args[0], (list, tuple)) else args
        if headers and len(vals) == len(headers):
            self._view_with_headers(vals, headers)
        else:
            self._view(vals)
        print()
        self.num += 1
"""


def parse_all_codes(args):
    code_trees = []
    for name in ("codes", "pre_codes", "post_codes", "loop_heads", "filters"):
        if name in args:
            code = '\n'.join(extend_codes(getattr(args, name) or []))
        try:
            tree = ast.parse(code)
            code_trees.append(tree)
        except SyntaxError:
            pass
    return code_trees


def check_field_variables_in_code(args):
    pattern = re.compile(r'^f\d+$')
    for tree in args.all_code_trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and pattern.match(node.id):
                return True
    return False


def check_wrapping_is_need(args):
    codes = extend_codes(args.codes)
    if not codes:
        return True
    try:
        tree = ast.parse(codes[-1])
    except SyntaxError:
        return True
    if not isinstance(tree.body[0], ast.Expr):
        return False
    if not isinstance(tree.body[0].value, ast.Call):
        return True
    if not isinstance(tree.body[0].value.func, ast.Name):
        return True
    return tree.body[0].value.func.id not in ('print', '_print')


def is_colored(args):
    if args.color == 'always':
        return True
    elif args.color == 'never':
        return False
    if environ.get('PYPIPE_VIEW_COLORED', 'true').lower() == 'false':
        return False
    return sys.stdout.isatty()


def paging_enabled(args):
    if args.output:
        return False
    if not sys.stdout.isatty():
        return False
    if args.paging is not None:
        return args.paging
    return environ.get('PYPIPE_PAGER_ENABLED', 'true').lower() == 'true'


def select_pager(args):
    pager = environ.get('PYPIPE_PAGER') or environ.get('PAGER') or 'less'
    if args.print:
        pager = environ.get('PYPIPE_PRINT_PAGER') or pager
    elif args.view:
        pager = environ.get('PYPIPE_VIEW_PAGER') or pager
    if pager.split()[0] == 'less':
        pager = pager + ' ' + environ.get('PYPIPE_LESS_OPTS', ' -R -F')
    return pager


def enable_pager(args):
    pager = select_pager(args)
    if shutil.which(pager.split()[0]) is None:
        return False
    proc = None
    stdout_save = sys.stdout
    stat = {"is_exiting": False}

    def on_exit():
        pass

    def sighandler(signum, frame):
        # When entering only "ppp" without using a pipe, pypipe continues
        # to wait for standard input and does not exit. In such cases,
        # you may want to terminate it with Ctrl-C. However, if Ctrl-C
        # is accepted while pypipe is waiting for he termination of the
        # pager in the on_exit, the terminal display may be corrupted.
        # Therefore, make Ctrl-C acceptable until just before the processing
        # reaches on_exit, and ignore it if it hasn't reached on_exit yet.
        pass

    proc = subprocess.Popen(
        pager.split(),
        stdin=subprocess.PIPE,
        universal_newlines=True,
        start_new_session=True,
    )
    sys.stdout = proc.stdin
    atexit.register(on_exit)
    signal.signal(signal.SIGINT, sighandler)
    return True


def indent(code, level=1):
    pass


def format_code(code, remove_comments=False, remove_abbrevs=False):
    pass


def _exec_code(code, args):
    pass


def exec_code(code, args):
    pass


def extend_codes(codes, comment=None):
    not_empty_codes = []
    if comment:
        not_empty_codes.append(f"# {comment}")
    if codes:
        for _codes in codes:
            not_empty_codes.extend(c.rstrip() for c in _codes.split("\n") if c.rstrip())
    return not_empty_codes


def is_json_needed(args):
    pass


def get_imports(args):
    pass


def get_auto_imports(args):

    pass


def get_optional_imports(args):
    pass


def gen_import(args):
    # Ensure that the import statements specified by the option comes later.
    # For example, if we want to use orjson and specify `import orjson as json`,
    # this import statement needs to be added after the import statement
    # `import json` added by pypipe.
    pass


def gen_pre(args):
    pass


def gen_post(args):
    pass


def gen_main(args, default_code, wrapper, level=1):
    pass


def gen_loop_filter(args, level=1):
    pass


def gen_loop_head_rec_csv(args):
    pass


def line_handler(args):

    pass


def rec_handler(args):
    pass


def csv_handler(args):
    pass


def text_handler(args):

    pass


def file_handler(args):

    pass


def load_custom_command(name):
    pass


def custom_handler(args):
    pass


def main(argv=sys.argv[1:]):
    def key_value(s):
        pass

    def field_type(s):
        pass

    parser = argparse.ArgumentParser(
        description='Python PiPe command line tool')

    parser.add_argument(
        '-V', '--version',
        action='version',
        version=f'pypipe {__version__}'
    )

    ## COMMON OPTIONS
    common_parser = argparse.ArgumentParser(add_help=False)
    common_parser.add_argument(
        "-v", '--view',
        action="store_true",
    )
    common_parser.add_argument(
        "-k", '--color',
        choices=['always', 'auto', 'never'],
        default='auto',
    )
    common_parser.add_argument(
        "-p", '--print',
        action="store_true",
        help="Only prints the generated code."
    )
    common_parser.add_argument(
        "-o", '--output',
        help="Output file"
    )
    common_parser.add_argument(
        "-q", '--no-comments',
        dest="no_comments",
        action="store_true",
    )
    common_parser.add_argument(
        "-r", '--no-abbrevs',
        dest="no_abbrevs",
        action="store_true",
    )
    common_parser.add_argument(
        "-n", '--no-wrapping',
        dest="no_wrapping",
        action="store_true"
    )
    common_parser.add_argument(
        "-i", '--import',
        dest="import_codes",
        action="append",
    )
    common_parser.add_argument(
        "-b", '--pre',
        dest="pre_codes",
        action="append",
    )
    common_parser.add_argument(
        "-a", '--post',
        dest="post_codes",
        action="append",
    )
    common_parser.add_argument(
        '-c', '--counter',
        action="store_true"
    )
    common_parser.add_argument(
        '-D', '--output-delimiter',
        dest="output_delimiter",
    )
    common_parser.add_argument(
        '-L', '--linebreak',
        action='store_const',
        const=r'\n',
        dest="output_delimiter",
    )
    common_parser.add_argument(
        '-F', '--output-format',
        choices=FORMAT_PRINT_FUNC.keys(),
        default='default',
        dest="output_format",
    )
    common_parser.add_argument(
        '-t', '--convert',
        action="store_true",
    )
    common_parser.add_argument(
        '--paging',
        dest="paging",
        action="store_const",
        const=True,
    )
    common_parser.add_argument(
        '--no-paging',
        dest="paging",
        action="store_const",
        const=False,
    )

    ## LOOP OPTIONS
    loop_parser = argparse.ArgumentParser(add_help=False)
    loop_parser.add_argument(
        "-e", "--loop-head",
        dest="loop_heads",
        default=[],
        action="append",
    )
    loop_parser.add_argument(
        "-f", "--filter",
        dest="filters",
        action="append",
    )

    ## REC AND CSV OPTIONS
    rec_csv_parser = argparse.ArgumentParser(add_help=False)
    rec_csv_parser.add_argument(
        '-l', '--field-length',
        dest="field_length",
        type=int,
    )
    rec_csv_parser.add_argument(
        '--type', '--field-type',
        dest="field_type",
        type=field_type,
        default={},
        help="ex) 1:i,3:j,5:b"
    )
    rec_csv_parser.add_argument(
        '-H', '--header',
        action="store_true",
    )

    # SUB COMMANDS
    subparsers = parser.add_subparsers(
        title="subcommands",
        help="show subcommands help: %(prog)s subcommand -h"
    )

    ## LINE
    line_parser = subparsers.add_parser(
        "line", aliases=['l'], parents=[common_parser, loop_parser])
    line_parser.add_argument(
        '-j', '--json',
        action="store_true"
    )
    line_parser.add_argument("codes", nargs='*')
    line_parser.set_defaults(handler=line_handler, command="line")

    ## REC
    rec_parser = subparsers.add_parser(
        "rec", aliases=['r', 'record'], parents=[common_parser, loop_parser, rec_csv_parser])
    rec_parser.add_argument("codes", nargs='*')
    rec_parser.add_argument(
        '-d', '--delimiter',
        default=r'\t'
    )
    rec_parser.add_argument(
        '-m', '--regex-match',
        dest="regex",
    )
    rec_parser.add_argument(
        '-C', '--csv',
        action='store_const',
        dest="delimiter",
        const=',',
    )
    rec_parser.add_argument(
        '-S', '--spaces',
        action='store_const',
        dest="delimiter",
        const=r'\s+',
    )
    rec_parser.set_defaults(handler=rec_handler, command="rec")

    ## CSV
    csv_parser = subparsers.add_parser(
        "csv", parents=[common_parser, loop_parser, rec_csv_parser])
    csv_parser.add_argument("codes", nargs='*')
    csv_parser.add_argument(
        '-d', '--delimiter',
        default=','
    )
    csv_parser.add_argument(
        '-O', '--csv-opt',
        dest="csv_opts",
        type=key_value,
        default=[],
        action="append",
    )
    csv_parser.add_argument(
        '-T', '--tsv',
        action='store_const',
        dest="delimiter",
        const=r'\t',
    )
    csv_parser.set_defaults(handler=csv_handler, command="csv")

    ## TEXT
    text_parser = subparsers.add_parser(
        "text", aliases=['t'], parents=[common_parser])
    text_parser.add_argument("codes", nargs='*')
    text_parser.add_argument(
        '-j', '--json',
        action="store_true"
    )
    text_parser.set_defaults(handler=text_handler, command="text")

    ## FILE
    file_parser = subparsers.add_parser(
        "file", aliases=['f'], parents=[common_parser, loop_parser])
    file_parser.add_argument("codes", nargs='*')
    file_parser.add_argument(
        "-m", "--mode",
        default='rt',
    )
    file_parser.add_argument(
        '-j', '--json',
        action="store_true"
    )
    file_parser.set_defaults(handler=file_handler, command="file")

   ## CUSTOM
    custom_parser = subparsers.add_parser(
        "custom", aliases=['c'], parents=[common_parser, loop_parser])
    custom_parser.add_argument(
        '-O', '--opt',
        action="append",
        dest="opts",
        default=[],
        type=key_value,
    )
    custom_parser.add_argument(
        "-N", "--name",
        required=True,
    )
    custom_parser.add_argument("codes", nargs='*')
    custom_parser.set_defaults(handler=custom_handler, command="custom")

    expected_1st_args = (
        "line", "l", "rec", "r", "csv", "text", "t", "file", "f", "custom", "c",
        "-h", "--help", "-V", "--version"
    )
    if len(argv) == 0 or argv[0] not in expected_1st_args:
        argv.insert(0, "line")

    args = parser.parse_args(argv)

    if args.output_delimiter is None:
        if 'delimiter' in args and args.delimiter and len(args.delimiter) == 1:
            args.output_delimiter = args.delimiter
        else:
            args.output_delimiter = r'\t'

    args.all_code_trees = list(parse_all_codes(args))
    if args.command in ("rec", "csv") and args.field_length is None:
        if check_field_variables_in_code(args):
            args.field_length = 0

    if not check_wrapping_is_need(args):
        args.no_wrapping = True

    args.colored = is_colored(args)
    if paging_enabled(args):
        enable_pager(args)

    args.handler(args)


if __name__ == '__main__':
    main()
