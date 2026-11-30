"""Subcommand rules for cloud, container, infrastructure, and database CLIs.

These tools reach live systems, so only looking is approved: listing, describing,
logs, versions, help, viewing settings, and Terraform/OpenTofu preview and
validation (a plan may write its output file inside the working directory or
.tmp/). Everything else prompts, including reads that print a secret or token and
every psql call. Both subcommands and flags are allowlists, so a flag that points
a tool at another server, writes a file, or logs credentials prompts because it
is unlisted.

A tool also prompts when run through `xargs` or `find -exec`, with a variable set
for it, or as a batch file.

These specs decide every call to their tools, with no AI fallback: a learned or
configured name, an `.exe` spelling, and a wrapper such as `timeout` or `env` all
lead to the same rules, so trusting `kubectl` in config still prompts on
`kubectl delete`.

Each tool is a spec for the subcommand engine in commands.py, marked `nested`
because its subcommands run several words deep (`gcloud compute instances list`):

  trusted      - full subcommand paths that are approved
  value_flags  - approved flags that take a value
  bare_flags   - approved flags that take none
  attached     - short value flags whose value may be written against them (`-ojson`)
  prefixes     - release-track words allowed ahead of a path
  info_flags   - flags that approve the tool when no subcommand is given
  help_depth   - how many subcommand words may precede a trailing --help
  guard        - callable(words, args) that can veto an approved path
"""
import itertools
import os
import re

from .paths import is_path_within_cwd, is_within_any_tmp_dir
from .shell import shell_tokenize

_EXECUTABLE_SUFFIX = re.compile(r'\.(exe|cmd|bat)$')


def _paths(groups, verbs):
    return {f'{group} {verb}' for group in groups for verb in verbs}


def _flags(text):
    return frozenset(text.split())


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

COMPOSE_VALUE_FLAGS = _flags(
    '-f --file -p --project-name --profile --env-file --project-directory --tail --since --until '
    '--format --filter')
COMPOSE_BARE_FLAGS = _flags(
    '-a --all -q --quiet --follow --no-color --no-trunc --timestamps -t --services --help -h '
    '--version -v')

# ------------------------------------------------------------- kubectl --------
KUBECTL_TRUSTED = {
    'get', 'describe', 'logs', 'top', 'version', 'api-resources', 'api-versions', 'explain',
    'events', 'help', 'cluster-info', 'config view', 'config get-contexts', 'config current-context',
    'config get-clusters', 'config get-users', 'auth can-i', 'auth whoami', 'rollout status',
    'rollout history',
}
# `-o`, alone or inside a short-flag cluster such as `-Ao`.
_OUTPUT_FLAG = re.compile(r'^(-[A-Za-z]*o|--output|--template)')


def _kubectl_guard(words, args):
    """Veto a secret that is described or formatted, which prints its contents, and
    `cluster-info dump`, which writes files."""
    if words[0] == 'cluster-info':
        return 'dump' not in words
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
_PLAN_FILE_FLAGS = ('-out', '-generate-config-out')


def _writable_plan_target(target, chdir):
    """Terraform resolves a relative output path against -chdir."""
    if not target:
        return False
    path = os.path.normpath(os.path.join(chdir, target))
    return is_path_within_cwd(path) or is_within_any_tmp_dir(path)


def _terraform_guard(words, args):
    """Veto `fmt` that rewrites files, `providers lock` and `mirror`, `show -json`
    (which prints sensitive values), and output files outside the working directory
    and .tmp/."""
    if words[0] == 'show' and '-json' in args:
        return False
    if words[0] == 'providers' and {'lock', 'mirror'} & set(words):
        return False
    if words[0] == 'fmt':
        # Flag parsing stops at the first directory or file argument.
        after = args[args.index('fmt') + 1:]
        leading = set(itertools.takewhile(lambda a: a.startswith('-'), after))
        if not {'-check', '-write=false'} & leading:
            return False
    chdir = ''
    targets = []
    for i, arg in enumerate(args):
        name, eq, value = arg.partition('=')
        if name == '-chdir':
            chdir = value
        elif name in _PLAN_FILE_FLAGS:
            targets.append(value if eq else ''.join(args[i + 1:i + 2]))
    return all(_writable_plan_target(target, chdir) for target in targets)


def _spec(trusted, value_flags=frozenset(), bare_flags=frozenset(), **rules):
    return {'nested': True, 'trusted': trusted, 'value_flags': value_flags,
            'bare_flags': bare_flags, **rules}


TERRAFORM_SPEC = _spec(
    TERRAFORM_TRUSTED,
    _flags('-chdir -out -generate-config-out -var -var-file -target -replace -lock-timeout '
           '-parallelism -state -id'),
    _flags('-check -recursive -diff -write=false -no-color -json -compact-warnings '
           '-detailed-exitcode -destroy -refresh-only -refresh=false -lock=false -input=false '
           '-version --version -help --help -h'),
    info_flags=_flags('-version --version -help --help -h'), guard=_terraform_guard,
)

CLOUD_SPECS = {
    'gcloud': _spec(
        GCLOUD_TRUSTED,
        _flags('--project --account --configuration --format --billing-project --filter --limit '
               '--sort-by --page-size --zone --zones --region --regions --location --folder '
               '--organization --cluster --instance --service --keyring --iam-account --managed-by '
               '--flatten --freshness --order --bucket'),
        _flags('--quiet -q --uri --all --recursive -r --long -l --help -h --version'),
        prefixes=('alpha', 'beta'), help_depth=8, info_flags=_flags('--version --help -h'),
    ),
    'gsutil': _spec(
        {'ls', 'du', 'stat', 'version', 'help'}, _flags('-p'),
        _flags('-m -q -l -L -r -a -b -h -s -c -e --help'), info_flags=_flags('--help -h'),
    ),
    'bq': _spec(
        {'ls', 'show', 'head', 'version', 'help'},
        _flags('--project_id --location --format --dataset_id -n --max_results --max_rows'),
        _flags('-a --all -d --datasets -j --jobs --schema --help -h'),
        info_flags=_flags('--help -h'),
    ),
    'az': _spec(
        AZ_TRUSTED,
        _flags('--subscription --output -o --query --resource-group -g --name -n --location -l '
               '--vault-name --account-name --registry --repository --cluster-name --scope '
               '--assignee --id --ids --top --start-time --end-time --resource-type --filter '
               '--auth-mode --vnet-name'),
        _flags('--only-show-errors --all --show-details -d --help -h --version'),
        attached=_flags('-o'), help_depth=8, info_flags=_flags('--version --help -h'),
    ),
    'aws': _spec(
        AWS_TRUSTED,
        _flags('--profile --region --output --query --filters --max-items --page-size '
               '--instance-ids --vpc-ids --group-ids --log-group-name --log-group-name-prefix '
               '--cluster --name --stack-status-filter --db-instance-identifier --max-results'),
        _flags('--no-cli-pager --no-paginate --recursive --human-readable --summarize --help '
               '--version'),
        info_flags=_flags('--version --help'),
    ),
    'docker': _spec(
        DOCKER_TRUSTED,
        COMPOSE_VALUE_FLAGS | _flags('--context -l --log-level --type -n --last'),
        COMPOSE_BARE_FLAGS | _flags('-D --debug -s --size --no-stream --digests --details'),
        info_flags=_flags('--version -v --help -h'),
    ),
    'docker-compose': _spec(
        set(COMPOSE_READS) | {'help'}, COMPOSE_VALUE_FLAGS, COMPOSE_BARE_FLAGS,
        info_flags=_flags('--version -v --help -h'),
    ),
    'kubectl': _spec(
        KUBECTL_TRUSTED,
        _flags('-n --namespace --context --cluster --user -o --output -l --selector '
               '--field-selector -f --filename -c --container --since --since-time --tail '
               '--sort-by --template --revision --types --for --api-group --verbs --limit-bytes '
               '--chunk-size --subresource --max-log-requests'),
        _flags('-A --all-namespaces -w --watch --show-labels --no-headers --previous -p --follow '
               '--timestamps --all-containers --prefix --recursive -R --minify --show-kind '
               '--ignore-not-found --client --short --namespaced --containers --list --help -h'),
        attached=_flags('-n -o -l'), info_flags=_flags('--help -h'), guard=_kubectl_guard,
    ),
    'terraform': TERRAFORM_SPEC,
    'tofu': TERRAFORM_SPEC,
    # SQL can't be judged from the command line, so every psql call prompts.
    'psql': _spec(set()),
}


def _program(token):
    return _EXECUTABLE_SUFFIX.sub('', re.split(r'[\\/]', token)[-1].lower())


def cloud_tool_name(word):
    """The spec name for a command word in any spelling Windows runs (`gcloud.cmd`,
    `Docker.EXE`, a full path), or None when the word has no spec here."""
    name = _program(word)
    return name if name in CLOUD_SPECS else None


def _flag_span(token, following, value_flags, bare_flags, attached=None):
    """How many tokens a flag covers, or None when it is unlisted. Handles `-rn 1`,
    `--signal=KILL`, and a value written against a short flag in `attached`
    (None allows that for every value flag). A value flag leaves a following token
    that starts with `-` to be judged as its own flag."""
    takes_next = 1 if following.startswith('-') else 2
    if token in bare_flags:
        return 1
    if token in value_flags:
        return takes_next
    if '=' in token and token.split('=', 1)[0] in value_flags:
        return 1
    if token.startswith('--'):
        return None
    for j in range(1, len(token)):
        flag = '-' + token[j]
        if flag in value_flags:
            if not token[j + 1:]:
                return takes_next
            return 1 if attached is None or flag in attached else None
        if flag not in bare_flags:
            return None
    return 1 if len(token) > 1 else None


def _subcommand_words(args, spec):
    """The non-flag arguments, or None when a flag is not one the spec lists."""
    words = []
    i = 0
    while i < len(args):
        token = args[i]
        if not token.startswith('-'):
            words.append(token)
            i += 1
            continue
        span = _flag_span(token, ''.join(args[i + 1:i + 2]), spec['value_flags'], spec['bare_flags'],
                          spec.get('attached', frozenset()))
        if span is None:
            return None
        i += span
    return words


def check_nested_tokens(tokens, spec):
    """Judge a nested-subcommand tool from its tokens, tool name first."""
    args = tokens[1:]
    if not spec['trusted']:
        return False
    info_flags = spec.get('info_flags', frozenset())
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
    return bool(tokens) and '=' not in tokens[0] and check_nested_tokens(tokens, spec)


# ------------------------------------------------------------ wrappers --------
# Commands that run the command line that follows them, each mapped to its own
# flags: (those taking a value, those taking none). A flag that changes where the
# command runs or splits a string into it (`env -C`, `env -S`) is left out.
WRAPPERS = {
    'env': (_flags('-u --unset'), _flags('- -- -i --ignore-environment')),
    'timeout': (_flags('-s --signal -k --kill-after'),
                _flags('-- --preserve-status --foreground -v --verbose')),
    'xargs': (_flags('-I -d --delimiter -a --arg-file -E -L -n -P -s --max-args --max-procs --max-chars'),
              _flags('-- -0 --null -r --no-run-if-empty -t --verbose -o -p')),
    'command': (frozenset(), _flags('-- -p')),
    'exec': (_flags('-a'), _flags('-- -c -l')),
    'nohup': (frozenset(), _flags('--')),
    'nice': (_flags('-n --adjustment'), _flags('--')),
    'time': (frozenset(), _flags('-- -p')),
}
_FIND_EXEC = ('-exec', '-execdir', '-ok', '-okdir')


def check_wrapped_cloud_tool(seg):
    """Judge a wrapper (`timeout 60 tofu apply`) by the cloud tool it runs.
    Returns None when the segment runs no tool listed here."""
    tokens = shell_tokenize(seg)
    command = list(itertools.dropwhile(lambda t: '=' in t and not t.startswith('-'), tokens))
    return _check_run(command, unseen=len(command) < len(tokens))


def _check_find(tokens):
    """`find -exec` appends file names, so a cloud tool under it always prompts."""
    for i, token in enumerate(tokens[:-1]):
        if token in _FIND_EXEC:
            run = tokens[i + 1:]
            if cloud_tool_name(run[0]) or _check_run(run, unseen=True) is not None:
                return False
    return None


def _check_run(tokens, unseen):
    """`unseen` marks a command that gets arguments or variables the rules can't
    judge (from `xargs`, `find`, or an assignment); a cloud tool under it always
    prompts."""
    program = _program(tokens[0]) if tokens else ''
    if program == 'find':
        return _check_find(tokens)
    if program not in WRAPPERS:
        return None
    # `command -v gcloud` only reports where a program is.
    if program == 'command' and any(t in ('-v', '-V') for t in tokens[1:2]):
        return None
    unseen = unseen or program == 'xargs'
    value_flags, bare_flags = WRAPPERS[program]
    awaiting_duration = program == 'timeout'
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if token.startswith('-'):
            span = _flag_span(token, ''.join(tokens[i + 1:i + 2]), value_flags, bare_flags)
            if span is None:
                # An unlisted flag hides where the command starts.
                mentioned = any(name in t.lower() for t in tokens[i:] for name in CLOUD_SPECS)
                return False if mentioned else None
            i += span
        elif '=' in token:
            unseen = True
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
        return _check_run(tokens[i:], unseen)
    if unseen or tokens[i].lower().endswith(('.cmd', '.bat')):
        return False
    return check_nested_tokens(tokens[i:], CLOUD_SPECS[name])
