"""Subcommand rules for cloud, container, infrastructure, and database CLIs.

These tools reach live systems, so only looking is approved: listing, describing,
logs, versions, help, viewing settings, and Terraform/OpenTofu preview and
validation. Everything else prompts, including reads that print a secret or token,
calls that point the tool at another server, and every psql call.

Each tool is a spec for the subcommand engine in commands.py, marked `nested`
because its subcommands run several words deep (`gcloud compute instances list`):

  trusted        - full subcommand paths that are approved
  prefixes       - release-track words allowed ahead of a path
  global_opts    - flags taking a separate value that may sit inside the path
  global_flags   - valueless flags that may sit inside the path
  info_flags     - flags that approve the tool when no subcommand is given
  help_depth     - how many subcommand words may precede a trailing --help
  server_flags   - flags that redirect the call or its credentials, so it prompts
  guard         - callable(words, args) that can veto an approved path

An unrecognized flag ends the subcommand path, because the next token may be its
value. A flag written `--name=value` carries its value and is skipped.
"""
import itertools
import os
import re

from .paths import is_path_within_cwd, is_within_any_tmp_dir
from .shell import shell_tokenize

_ASSIGNMENT = re.compile(r'^\w+=')
_EXECUTABLE_SUFFIX = re.compile(r'\.(exe|cmd|bat)$')


def _paths(groups, verbs):
    return {f'{group} {verb}' for group in groups for verb in verbs}


# -------------------------------------------------------------- gcloud --------
GCLOUD_GROUPS = {
    'app services', 'app versions', 'artifacts docker images', 'artifacts repositories',
    'billing accounts', 'billing projects', 'builds', 'compute addresses',
    'compute disks', 'compute firewall-rules', 'compute images', 'compute instances',
    'compute machine-types', 'compute networks', 'compute networks subnets', 'compute regions',
    'compute snapshots', 'compute zones', 'config configurations', 'container clusters',
    'container node-pools', 'dns managed-zones', 'dns record-sets', 'functions', 'iam roles',
    'iam service-accounts', 'iam service-accounts keys', 'logging logs', 'logging sinks',
    'organizations', 'projects', 'pubsub subscriptions', 'pubsub topics', 'resource-manager folders',
    'run jobs', 'run revisions', 'run services', 'scheduler jobs', 'secrets', 'secrets versions',
    'services', 'services api-keys', 'sql backups', 'sql databases', 'sql instances',
    'storage buckets',
}
# `auth describe` prints stored credentials, so only `auth list` is approved there.
GCLOUD_TRUSTED = _paths(GCLOUD_GROUPS, ('list', 'describe')) | {
    'version', 'info', 'help', 'topic', 'auth list', 'config list', 'config get',
    'config get-value', 'components list', 'logging read', 'storage ls', 'storage du',
    'projects get-iam-policy', 'organizations get-iam-policy', 'iam service-accounts get-iam-policy',
}

# ------------------------------------------------------------------ az --------
AZ_GROUPS = {
    'account', 'acr', 'acr repository', 'ad app', 'ad group', 'ad sp', 'ad user', 'aks',
    'deployment group', 'functionapp', 'group', 'keyvault', 'keyvault secret', 'monitor activity-log',
    'network nsg', 'network vnet', 'resource', 'role assignment', 'role definition',
    'storage account', 'storage container', 'vm', 'webapp',
}
# `keyvault secret show` prints the secret, so only listing is approved there.
AZ_TRUSTED = (_paths(AZ_GROUPS, ('list', 'show')) - {'keyvault secret show'}) | {'version', 'help'}

# ----------------------------------------------------------------- aws --------
# Operations are listed one by one, because many AWS list and describe calls
# return secrets.
AWS_TRUSTED = {
    'help', 's3 ls', 's3api list-buckets', 'sts get-caller-identity', 'configure list',
    'iam list-users', 'iam list-roles', 'iam list-groups', 'iam list-policies',
    'logs describe-log-groups', 'logs describe-log-streams', 'rds describe-db-instances',
    'eks list-clusters', 'ecs list-clusters', 'ecs list-services', 'route53 list-hosted-zones',
    'cloudformation list-stacks',
} | _paths(('ec2',), (
    'describe-instances', 'describe-vpcs', 'describe-subnets', 'describe-security-groups',
    'describe-regions', 'describe-availability-zones', 'describe-volumes',
))


# -------------------------------------------------------------- docker --------
COMPOSE_READS = ('ps', 'ls', 'logs', 'images', 'top', 'version', 'port')
DOCKER_TRUSTED = {
    'ps', 'images', 'logs', 'inspect', 'version', 'info', 'top', 'port', 'diff', 'history',
    'stats', 'search', 'events', 'help', 'manifest inspect',
} | _paths(('compose',), COMPOSE_READS) | _paths(
    ('container',), ('ls', 'list', 'ps', 'inspect', 'logs', 'top', 'port', 'diff', 'stats')
) | _paths(('image',), ('ls', 'list', 'inspect', 'history')) | _paths(
    ('volume', 'network'), ('ls', 'list', 'inspect')
) | _paths(('system',), ('df', 'info', 'events')) | _paths(
    ('context',), ('ls', 'list', 'inspect', 'show')
) | _paths(('buildx',), ('ls', 'inspect', 'version'))

COMPOSE_OPTS = {'-f', '--file', '-p', '--project-name', '--profile', '--env-file', '--project-directory'}
DOCKER_SERVER_FLAGS = {'-H', '--host'}

# ------------------------------------------------------------- kubectl --------
KUBECTL_TRUSTED = {
    'get', 'describe', 'logs', 'top', 'version', 'api-resources', 'api-versions', 'explain',
    'events', 'help', 'cluster-info', 'config view', 'config get-contexts', 'config current-context',
    'config get-clusters', 'config get-users', 'auth can-i', 'auth whoami', 'rollout status',
    'rollout history',
}
# `-o`, alone or inside a short-flag cluster such as `-Ao`.
_OUTPUT_FLAG = re.compile(r'^(-[A-Za-z]*o|--output|--template)')
# Verbose logging prints response bodies and request headers.
_VERBOSITY_FLAG = re.compile(r'^(-[A-Za-z]*v(=|\d|$)|--v(=|$))')


def _kubectl_guard(words, args):
    """Veto reads that print credentials (raw API paths, unredacted config, verbose
    logs, a secret that is described or formatted) and `cluster-info dump`, which
    writes files."""
    if any(a.split('=', 1)[0] in ('--raw', '--flatten') or _VERBOSITY_FLAG.match(a) for a in args):
        return False
    if words[0] == 'cluster-info':
        return 'dump' not in args
    if not any('secret' in a.lower() for a in args):
        return True
    if words[0] == 'describe':
        return False
    return not (words[0] == 'get' and any(_OUTPUT_FLAG.match(a) for a in args))


# ----------------------------------------------------- terraform / tofu --------
TERRAFORM_TRUSTED = {
    'version', 'validate', 'plan', 'show', 'graph', 'help', 'fmt', 'providers', 'state list',
    'workspace list', 'workspace show',
}
_PLAN_FILE_FLAGS = ('out', 'generate-config-out', 'json-into')


def _writable_plan_target(target, chdir):
    """Terraform resolves a relative output path against -chdir."""
    if not target:
        return False
    path = os.path.normpath(os.path.join(chdir, target))
    return is_path_within_cwd(path) or is_within_any_tmp_dir(path)


def _terraform_guard(words, args):
    """Veto `fmt` that rewrites files, `providers lock` and `mirror`, flags that
    print sensitive values, and output files outside the working directory and
    .tmp/."""
    flags = {}
    for i, arg in enumerate(args):
        if not arg.startswith('-'):
            continue
        name, eq, value = arg.lstrip('-').partition('=')
        flags.setdefault(name, []).append(value if eq else ''.join(args[i + 1:i + 2]))
    chdir = flags.get('chdir', [''])[-1]
    if'show-sensitive' in flags or ('json' in flags and words[0] == 'show'):
        return False
    if words[0] == 'providers' and {'lock', 'mirror'} & set(args):
        return False
    if words[0] == 'fmt':
        # Flag parsing stops at the first directory or file argument.
        after = args[args.index('fmt') + 1:]
        leading = {a.lstrip('-') for a in itertools.takewhile(lambda a: a.startswith('-'), after)}
        negated = {a.lstrip('-') for a in after} & {'check=false', 'write=true'}
        if negated or not {'check', 'check=true', 'write=false'} & leading:
            return False
    return all(_writable_plan_target(target, chdir)
               for name in _PLAN_FILE_FLAGS for target in flags.get(name, ()))


def _spec(trusted, **rules):
    return {'nested': True, 'trusted': trusted, **rules}


TERRAFORM_SPEC = _spec(
    TERRAFORM_TRUSTED, guard=_terraform_guard,
    info_flags={'-version', '--version', '-help', '--help', '-h'},
)

CLOUD_SPECS = {
    'gcloud': _spec(
        GCLOUD_TRUSTED, prefixes=('alpha', 'beta'), help_depth=8,
        info_flags={'--version', '--help', '-h'},
        global_opts={'--project', '--account', '--configuration', '--format', '--verbosity',
                     '--billing-project'},
        global_flags={'--quiet', '-q'},
    ),
    'gsutil': _spec(
        {'ls', 'du', 'stat', 'version', 'help'}, global_flags={'-m', '-q'},
        info_flags={'--help', '-h'},
    ),
    'bq': _spec(
        {'ls', 'show', 'head', 'version', 'help'}, info_flags={'--help', '-h'},
        global_opts={'--project_id', '--location', '--format', '--dataset_id'},
        server_flags={'--api', '--bigqueryrc'},
    ),
    'az': _spec(
        AZ_TRUSTED, help_depth=8, info_flags={'--version', '--help', '-h'},
        global_opts={'--subscription', '--output', '-o', '--query'},
        global_flags={'--only-show-errors'},
    ),
    'aws': _spec(
        AWS_TRUSTED, info_flags={'--version', '--help'},
        global_opts={'--profile', '--region', '--output', '--query'},
        global_flags={'--no-cli-pager', '--no-paginate'},
        server_flags={'--endpoint-url'},
    ),
    'docker': _spec(
        DOCKER_TRUSTED, info_flags={'--version', '-v', '--help', '-h'},
        global_opts={'--context', '-l', '--log-level'} | COMPOSE_OPTS,
        global_flags={'-D', '--debug'}, server_flags=DOCKER_SERVER_FLAGS | {'--config'},
    ),
    'docker-compose': _spec(
        set(COMPOSE_READS) | {'help'}, global_opts=COMPOSE_OPTS,
        info_flags={'--version', '-v', '--help', '-h'}, server_flags=DOCKER_SERVER_FLAGS,
    ),
    'kubectl': _spec(
        KUBECTL_TRUSTED, guard=_kubectl_guard, info_flags={'--help', '-h'},
        global_opts={'-n', '--namespace', '--context', '--cluster', '--user'},
        global_flags={'-A', '--all-namespaces'},
        server_flags={'-s', '--server', '--kubeconfig', '--token'},
    ),
    'terraform': TERRAFORM_SPEC,
    'tofu': TERRAFORM_SPEC,
    # SQL can't be judged from the command line, so every psql call prompts.
    'psql': _spec(set()),
}


def cloud_tool_name(word):
    """The spec name for a command word in any spelling Windows runs (`gcloud.cmd`,
    `Docker.EXE`, a full path), or None when the word has no spec here."""
    name = re.split(r'[\\/]', word)[-1].lower()
    name = _EXECUTABLE_SUFFIX.sub('', name)
    return name if name in CLOUD_SPECS else None


def _redirects_call(arg, server_flags):
    """True for a server flag in any spelling: a short flag alone, with its value
    attached, or ending a cluster of valueless flags (`-As`); a long flag
    abbreviated (`--endpoint`) or written with one dash (`-api`)."""
    name = arg.split('=', 1)[0]
    for flag in server_flags:
        if len(flag) == 2:
            if re.match(rf'-[ADRiqtw]*{flag[1]}', arg):
                return True
        elif name == flag[1:] or (len(name) > 3 and flag.startswith(name)):
            return True
    return False


def _subcommand_words(args, spec):
    """The subcommand path (plus any positionals) up to the first unknown flag."""
    words = []
    i = 0
    while i < len(args):
        token = args[i]
        if token in spec.get('global_opts', ()):
            i += 2
            continue
        if not token.startswith('-'):
            words.append(token)
        elif token not in spec.get('global_flags', ()) and '=' not in token:
            break
        i += 1
    return words


def check_nested_tokens(tokens, spec):
    """Judge a nested-subcommand tool from its tokens, tool name first."""
    args = tokens[1:]
    if not spec['trusted']:
        return False
    if any(_redirects_call(a, spec.get('server_flags', ())) for a in args):
        return False
    info_flags = spec.get('info_flags', set())
    # A bare tool, or one given only help and version flags, prints usage.
    if all(a in info_flags for a in args):
        return True
    if args[-1] in ('--help', '-h') and args[-1] in info_flags:
        preceding = args[:-1]
        if len(preceding) <= spec.get('help_depth', 1) and not any(a.startswith('-') for a in preceding):
            return True

    words = _subcommand_words(args, spec)
    if words and words[0] in spec.get('prefixes', ()):
        words = words[1:]
    if not words:
        return False
    approved = any(' '.join(words[:n]) in spec['trusted'] for n in range(1, len(words) + 1))
    guard = spec.get('guard')
    return approved and (guard is None or guard(words, args))


def check_nested_segment(seg, spec):
    """A segment that sets a variable for the tool prompts, since a variable can
    point the tool at another server or credential file."""
    tokens = shell_tokenize(seg)
    return bool(tokens) and not _ASSIGNMENT.match(tokens[0]) and check_nested_tokens(tokens, spec)


# ------------------------------------------------------------ wrappers --------
# Commands that run the command line that follows them, each mapped to its own
# flags: (those taking a value, those taking none). A flag that changes where the
# command runs or splits a string into it (`env -C`, `env -S`) is left out.
WRAPPERS = {
    'env': ({'-u', '--unset'}, {'-', '-i', '--ignore-environment'}),
    'timeout': ({'-s', '--signal', '-k', '--kill-after'},
                {'--preserve-status', '--foreground', '-v', '--verbose'}),
    'xargs': ({'-I', '-d', '--delimiter', '-a', '--arg-file', '-E', '-L', '-n', '-P', '-s',
               '--max-args', '--max-procs', '--max-chars'},
              {'-0', '--null', '-r', '--no-run-if-empty', '-t', '--verbose', '-o', '-p'}),
    'command': (set(), {'-p'}),
    'exec': ({'-a'}, {'-c', '-l'}),
    'nohup': (set(), set()),
    'nice': ({'-n', '--adjustment'}, set()),
    'time': (set(), {'-p'}),
}
_FIND_EXEC = ('-exec', '-execdir', '-ok', '-okdir')


def _program(token):
    return _EXECUTABLE_SUFFIX.sub('', re.split(r'[\\/]', token)[-1].lower())


def _flag_span(token, value_flags, bare_flags):
    """How many tokens a wrapper's flag covers, or None when the token is not one
    of the wrapper's listed flags. Handles `-n1`, `-rn 1`, and `--signal=KILL`."""
    if token in bare_flags or token == '--':
        return 1
    if token in value_flags:
        return 2
    if token.startswith('--'):
        return 1 if '=' in token and token.split('=', 1)[0] in value_flags else None
    for j in range(1, len(token)):
        flag = '-' + token[j]
        if flag in value_flags:
            return 1 if token[j + 1:] else 2
        if flag not in bare_flags:
            return None
    return 1


def check_wrapped_cloud_tool(word, seg):
    """Judge a wrapper (`timeout 60 tofu apply`) by the cloud tool it runs.
    Returns None when the segment runs no tool listed here."""
    return _check_run(_program(word), shell_tokenize(seg))


def _check_find(tokens):
    """`find -exec` appends file names, so a cloud tool under it always prompts."""
    for i, token in enumerate(tokens[:-1]):
        if token in _FIND_EXEC:
            run = tokens[i + 1:]
            if cloud_tool_name(run[0]) or _check_run(_program(run[0]), run, appended=True) is not None:
                return False
    return None


def _check_run(program, tokens, appended=False, altered=False):
    """`appended` marks a command that receives arguments the hook never sees
    (from `xargs` or `find`) and `altered` one run with extra variables set; a
    cloud tool under either always prompts."""
    if program == 'find':
        return _check_find(tokens)
    if program not in WRAPPERS:
        return None
    # `command -v gcloud` only reports where a program is.
    if program == 'command' and any(t in ('-v', '-V') for t in tokens[1:2]):
        return None
    appended = appended or program == 'xargs'
    value_flags, bare_flags = WRAPPERS[program]
    awaiting_duration = program == 'timeout'
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if token.startswith('-'):
            span = _flag_span(token, value_flags, bare_flags)
            if span is None:
                # An unlisted flag hides where the command starts.
                mentioned = any(name in t.lower() for t in tokens[i:] for name in CLOUD_SPECS)
                return False if mentioned else None
            i += span
        elif _ASSIGNMENT.match(token):
            altered = True
            i += 1
        elif awaiting_duration:
            awaiting_duration = False
            i += 1
        else:
            break
    if i >= len(tokens):
        return None
    name = cloud_tool_name(tokens[i])
    if name is None:
        return _check_run(_program(tokens[i]), tokens[i:], appended, altered)
    return not (appended or altered) and check_nested_tokens(tokens[i:], CLOUD_SPECS[name])
