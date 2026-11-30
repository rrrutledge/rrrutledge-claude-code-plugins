"""Subcommand rules for cloud, container, infrastructure, and database CLIs.

These tools reach live systems, so only looking is approved: listing, describing,
logs, versions, help, viewing settings, and Terraform/OpenTofu preview and
validation. Everything else prompts, including reads that print a secret or token.

Each tool is a spec for the subcommand engine in commands.py, marked `nested`
because its subcommands run several words deep (`gcloud compute instances list`):

  trusted      - full subcommand paths that are approved
  global_opts  - flags taking a separate value that may sit inside the path
  global_flags - valueless flags that may sit inside the path
  info_flags   - flags that approve the tool when no subcommand is given
  help_depth   - how many subcommand words may precede a trailing --help
  specials     - {first word: callable(words, tokens)} for one-off rules
  match        - callable(words) approving paths by pattern
  guard        - callable(words, tokens) that can veto an approved path

An unrecognized flag ends the subcommand path, because the next token may be its
value. A flag written `--name=value` carries its value and is skipped.
"""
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
    'auth', 'billing accounts', 'billing projects', 'builds', 'compute addresses',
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
GCLOUD_TRUSTED = _paths(GCLOUD_GROUPS, ('list', 'describe')) | {
    'version', 'info', 'help', 'topic', 'config list', 'config get', 'config get-value',
    'components list', 'logging read', 'storage ls', 'storage du',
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
AWS_TRUSTED = {'help', 's3 ls', 'sts get-caller-identity', 'configure list'}
# Describe calls whose response carries a client secret.
AWS_SECRET_READS = {('cognito-idp', 'describe-user-pool-client')}


def _aws_match(words):
    if len(words) < 2 or tuple(words[:2]) in AWS_SECRET_READS:
        return False
    return words[1] == 'help' or words[1].startswith(('list-', 'describe-'))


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

# ------------------------------------------------------------- kubectl --------
KUBECTL_TRUSTED = {
    'get', 'describe', 'logs', 'top', 'version', 'api-resources', 'api-versions', 'explain',
    'events', 'help', 'config view', 'config get-contexts', 'config current-context',
    'config get-clusters', 'config get-users', 'auth can-i', 'auth whoami', 'rollout status',
    'rollout history',
}


def _kubectl_cluster_info_ok(words, tokens):
    # `cluster-info dump` can write files.
    return 'dump' not in tokens


def _kubectl_guard(words, tokens):
    """Veto reads that print credentials: raw API paths, unredacted config, and a
    secret printed through an output format."""
    if any(t.split('=', 1)[0] == '--raw' for t in tokens):
        return False
    if words[:1] != ['get']:
        return True
    formatted = any(t.startswith(('-o', '--output', '--template')) for t in tokens)
    return not (formatted and any('secret' in t.lower() for t in tokens))


# ----------------------------------------------------- terraform / tofu --------
TERRAFORM_TRUSTED = {
    'version', 'validate', 'plan', 'show', 'graph', 'help', 'state list', 'workspace list',
    'workspace show',
}


def _terraform_fmt_ok(words, tokens):
    return any(t.lstrip('-') in ('check', 'check=true', 'write=false') for t in tokens)


def _terraform_providers_ok(words, tokens):
    # Bare `providers` and `providers schema` read; `lock` and `mirror` write.
    return not {'lock', 'mirror'} & set(tokens)


def _terraform_guard(words, tokens):
    """Veto flags that print sensitive values, and plan files written outside the
    working directory and .tmp/."""
    for i, token in enumerate(tokens):
        if not token.startswith('-'):
            continue
        name, eq, value = token.lstrip('-').partition('=')
        if name == 'show-sensitive' or (name == 'json' and words[:1] == ['show']):
            return False
        if name in ('out', 'generate-config-out'):
            target = value if eq else ''.join(tokens[i + 1:i + 2])
            if not (target and (is_path_within_cwd(target) or is_within_any_tmp_dir(target))):
                return False
    return True


def _spec(command, trusted, **rules):
    return {'command': command, 'nested': True, 'trusted': trusted, **rules}


def _terraform_spec(command):
    return _spec(
        command, TERRAFORM_TRUSTED, guard=_terraform_guard,
        specials={'fmt': _terraform_fmt_ok, 'providers': _terraform_providers_ok},
        info_flags={'-version', '--version', '-help', '--help', '-h'},
    )


CLOUD_SPECS = {
    'gcloud': _spec(
        'gcloud', GCLOUD_TRUSTED, help_depth=8, info_flags={'--version', '--help', '-h'},
        global_opts={'--project', '--account', '--configuration', '--format', '--verbosity',
                     '--billing-project'},
        global_flags={'--quiet', '-q'},
    ),
    'gsutil': _spec(
        'gsutil', {'ls', 'du', 'stat', 'version', 'help'}, global_flags={'-m', '-q'},
        info_flags={'--help', '-h'},
    ),
    'bq': _spec(
        'bq', {'ls', 'show', 'head', 'version', 'help'}, info_flags={'--help', '-h'},
        global_opts={'--project_id', '--location', '--format', '--dataset_id'},
    ),
    'az': _spec(
        'az', AZ_TRUSTED, help_depth=8, info_flags={'--version', '--help', '-h'},
        global_opts={'--subscription', '--output', '-o', '--query'},
        global_flags={'--only-show-errors'},
    ),
    'aws': _spec(
        'aws', AWS_TRUSTED, match=_aws_match, info_flags={'--version', '--help'},
        global_opts={'--profile', '--region', '--output', '--endpoint-url', '--query'},
        global_flags={'--no-cli-pager', '--no-paginate'},
    ),
    'docker': _spec(
        'docker', DOCKER_TRUSTED, info_flags={'--version', '-v', '--help', '-h'},
        global_opts={'--context', '-H', '--host', '-l', '--log-level'} | COMPOSE_OPTS,
        global_flags={'-D', '--debug'},
    ),
    'docker-compose': _spec(
        'docker-compose', set(COMPOSE_READS) | {'help'}, global_opts=COMPOSE_OPTS,
        info_flags={'--version', '-v', '--help', '-h'},
    ),
    'kubectl': _spec(
        'kubectl', KUBECTL_TRUSTED, guard=_kubectl_guard, info_flags={'--help', '-h'},
        specials={'cluster-info': _kubectl_cluster_info_ok},
        global_opts={'-n', '--namespace', '--context', '--cluster', '--user', '--kubeconfig'},
        global_flags={'-A', '--all-namespaces'},
    ),
    'terraform': _terraform_spec('terraform'),
    'tofu': _terraform_spec('tofu'),
    # SQL can't be judged from the command line, so every psql call prompts.
    'psql': _spec('psql', set()),
}


def cloud_tool_name(word):
    """The spec name for a command word in any spelling Windows runs (`gcloud.cmd`,
    `Docker.EXE`, a full path), or None when the word has no spec here."""
    name = re.split(r'[\\/]', word)[-1].lower()
    name = _EXECUTABLE_SUFFIX.sub('', name)
    return name if name in CLOUD_SPECS else None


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


def check_nested_tokens(tokens, spec, bare_ok=True):
    """Judge a nested-subcommand tool from its tokens, tool name first.
    `bare_ok` approves the tool with no arguments at all, which prints usage."""
    args = tokens[1:]
    if not spec['trusted']:
        return False
    if not args:
        return bare_ok
    info_flags = spec.get('info_flags', set())
    if all(a in info_flags for a in args):
        return True
    if args[-1] in ('--help', '-h') and args[-1] in info_flags:
        preceding = args[:-1]
        if len(preceding) <= spec.get('help_depth', 1) and not any(a.startswith('-') for a in preceding):
            return True

    words = _subcommand_words(args, spec)
    if spec['command'] == 'gcloud' and words[:1] in (['alpha'], ['beta']):
        words = words[1:]
    if not words:
        return False
    special = spec.get('specials', {}).get(words[0])
    if special:
        approved = special(words, args)
    else:
        approved = any(' '.join(words[:n]) in spec['trusted'] for n in range(1, len(words) + 1))
        approved = approved or bool(spec.get('match') and spec['match'](words))
    guard = spec.get('guard')
    return approved and (guard is None or guard(words, args))


def check_nested_segment(seg, spec):
    tokens = shell_tokenize(seg)
    while tokens and _ASSIGNMENT.match(tokens[0]):
        tokens = tokens[1:]
    return bool(tokens) and check_nested_tokens(tokens, spec)


# ------------------------------------------------------------ wrappers --------
# Commands that run the command line that follows them, mapped to their own flags
# that take a separate value.
WRAPPER_VALUE_FLAGS = {
    'env': {'-u', '--unset', '-C', '--chdir'},
    'timeout': {'-s', '--signal', '-k', '--kill-after'},
    'xargs': {'-I', '-d', '--delimiter', '-a', '--arg-file', '-E', '-L', '-n', '-P', '-s'},
    'command': set(),
    'exec': {'-a'},
    'nohup': set(),
    'nice': {'-n', '--adjustment'},
    'time': set(),
}
_DURATION = re.compile(r'^\d+(\.\d+)?[smhd]?$')
_FIND_EXEC = ('-exec', '-execdir', '-ok', '-okdir')


def check_wrapped_cloud_tool(word, seg):
    """Judge a wrapper (`timeout 60 tofu apply`) by the cloud tool it runs.
    Returns None when the segment wraps no tool listed here."""
    tokens = shell_tokenize(seg)
    if word == 'find':
        runs_tool = any(t in _FIND_EXEC and cloud_tool_name(tokens[i + 1])
                        for i, t in enumerate(tokens[:-1]))
        return False if runs_tool else None
    return _check_wrapper(word, tokens)


def _check_wrapper(word, tokens):
    if word not in WRAPPER_VALUE_FLAGS:
        return None
    # `command -v gcloud` only reports where a program is.
    if word == 'command' and any(t in ('-v', '-V') for t in tokens[1:2]):
        return None
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if token in WRAPPER_VALUE_FLAGS[word]:
            i += 2
        elif token.startswith('-') or _ASSIGNMENT.match(token) or (word == 'timeout' and _DURATION.match(token)):
            i += 1
        else:
            break
    if i >= len(tokens):
        return None
    if tokens[i] in WRAPPER_VALUE_FLAGS:
        return _check_wrapper(tokens[i], tokens[i:])
    name = cloud_tool_name(tokens[i])
    if name is None:
        return None
    # xargs appends arguments the hook never sees.
    return word != 'xargs' and check_nested_tokens(tokens[i:], CLOUD_SPECS[name], bare_ok=False)
