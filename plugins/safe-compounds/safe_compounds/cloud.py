"""Subcommand rules for cloud, container, infrastructure, and database CLIs.

These tools reach live systems, so what is approved is looking (listing,
describing, logs, versions, help, viewing settings, and Terraform/OpenTofu
preview and validation, where a plan may write its output file inside the working
directory or .tmp/, and `fmt` may reformat files there too) and one local setup step that validation needs,
`init` in a working or trusted folder (`_init_is_safe` says which forms), and Terraform/OpenTofu
`apply -auto-approve` in a folder whose configuration touches only local state
(`_config_is_local_only` says which). Everything else
prompts, including reads that print a secret or token and every psql call. Both
subcommands and flags are allowlists, so a flag that points a tool at another
server, writes a file, or logs credentials prompts because it is unlisted.

A tool also prompts when run through `xargs` or `find -exec`, with a variable set
for it, or as a batch file. wrappers.py finds the command a wrapper runs.

These specs decide every call to their tools, with no AI fallback: a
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

from .paths import is_in_trusted_location, is_path_within_cwd, resolve_against_cwd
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
    'container node-pools', 'dns managed-zones', 'dns record-sets',
    'essential-contacts',  # notification email addresses; only list and describe are read-only
    'functions', 'iam roles',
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
    'workspace list', 'workspace show', 'init', 'apply',
}
_PLAN_FILE_FLAGS = ('-out', '-generate-config-out')
_INIT_FLAGS = {
    'init', '-backend=false', '-input=false', '-no-color', '-json', '-compact-warnings',
    '-get=false', '-lockfile=readonly',
}


def _init_is_safe(args):
    """`init` installs the providers and modules the configuration names, writing
    `.terraform/` and the lock file, and connects to the backend the configuration
    declares, with or without `-backend=false`. Its folder must be the working
    directory, one inside it, or a trusted location (`is_in_trusted_location` in
    `paths.py`), the folder `-chdir` names: the configuration there is code the
    session or its repo already holds, so what it declares is as trusted as the
    folder. The providers it installs run under `validate` and `plan`, the
    same trade as a package install.

    The other forms prompt: `-migrate-state`, `-reconfigure`, `-force-copy` and
    `-backend-config` change the backend or move state; `-upgrade` moves the
    pinned versions; `-from-module` copies outside files in; `-plugin-dir` loads
    providers from any folder; `-var` and `-var-file` can change which module
    OpenTofu downloads; `-json-into` writes a file anywhere. Any other flag is
    unreviewed."""
    chdirs = [a.partition('=')[2] for a in args if a.startswith('-chdir=')]
    rest = [a for a in args if not a.startswith('-chdir=')]
    return (set(rest) <= _INIT_FLAGS
            and _writable_target('.', chdirs[-1] if chdirs else ''))


_APPLY_FLAGS = {'apply', '-auto-approve', '-no-color', '-input=false', '-compact-warnings'}
_APPLY_TOP_BLOCKS = {'variable', 'output', 'locals', 'terraform', 'resource', 'data',
                     'provider', 'moved', 'check'}
_HCL_TOKEN = re.compile(
    r'#[^\n]*|//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|<<-?\s*(\w+)\n.*?\n\s*\1\b|[{}]|[^\s{}"#/<]+|.',
    re.S)


def _hcl_top_level(text):
    """Top-level blocks of one HCL file as (words, body-text) pairs, or None when the
    braces don't balance. Comments are dropped, and strings and heredocs are read as
    one token each, so a brace inside one doesn't count."""
    tokens = [m.group(0) for m in _HCL_TOKEN.finditer(text)
              if not m.group(0).startswith(('#', '//', '/*'))]
    blocks, words, depth, body = [], [], 0, []
    for tok in tokens:
        if tok == '{':
            if depth:
                body.append(tok)
            depth += 1
        elif tok == '}':
            depth -= 1
            if depth < 0:
                return None
            if depth:
                body.append(tok)
            else:
                blocks.append((words, ' '.join(body)))
                words, body = [], []
        elif depth:
            body.append(tok)
        elif tok.strip():
            words.append(tok)
    return blocks if depth == 0 and not words else None


def _config_is_local_only(folder):
    """True when every configuration file in `folder` can touch nothing but local
    state in that folder, so `apply` there reaches no cloud account. Only the
    `terraform_data`, `random` and `null` providers qualify: they make no network
    call and write no file. The folder prompts when it has a `.tf.json` or an
    override file, a `module`, `backend`, `cloud` or `provisioner`, a provider
    block or `required_providers` source outside those three, a resource or data
    source of another provider, or any top-level block this doesn't know. Whatever
    the parser can't read as expected prompts, as it does without this rule."""
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    if any(n.endswith('.tf.json') or n.startswith('override.')
           or n.endswith('_override.tf') for n in names):
        return False
    files = [n for n in names if n.endswith('.tf')]
    if not files:
        return False
    for name in files:
        try:
            with open(os.path.join(folder, name), encoding='utf-8') as fh:
                blocks = _hcl_top_level(fh.read())
        except (OSError, UnicodeDecodeError):
            return False
        if blocks is None:
            return False
        for words, body in blocks:
            kind = words[0]
            if kind not in _APPLY_TOP_BLOCKS:
                return False
            if re.search(r'\b(provisioner|backend|cloud|module|source|local-exec)\b', body) \
                    and kind != 'terraform':
                return False
            if kind in ('resource', 'data', 'provider'):
                label = words[1].strip('"') if len(words) > 1 else ''
                if kind == 'provider':
                    if label not in ('random', 'null'):
                        return False
                elif not label.startswith(('terraform_data', 'random_', 'null_')):
                    return False
            if kind == 'terraform':
                if re.search(r'\b(backend|cloud)\b', body):
                    return False
                for src in re.findall(r'source\s*=\s*"([^"]*)"', body):
                    if src.split('/')[-1] not in ('random', 'null'):
                        return False
    return True


def _apply_is_safe(args):
    """`apply -auto-approve` changes whatever the configuration declares, so it is
    approved only for a folder the working directory or a trusted location holds
    (the `-chdir` folder, or `.`) whose configuration `_config_is_local_only`
    reads as touching nothing outside it. The state it writes sits in that folder.
    Passing flags: `-chdir`, `-auto-approve`, `-no-color`, `-input=false`,
    `-compact-warnings`, and `-var name=value`. A plan file, `-var-file`, `-target`,
    `-replace`, `-destroy`, `-state`, `-lock=false` and any other flag prompt."""
    chdirs = [a.partition('=')[2] for a in args if a.startswith('-chdir=')]
    chdir = chdirs[-1] if chdirs else ''
    rest = [a for a in args if not a.startswith('-chdir=')]
    i = 0
    while i < len(rest):
        if rest[i] == '-var':
            i += 2
        elif rest[i] in _APPLY_FLAGS:
            i += 1
        else:
            return False
    return (_writable_target('.', chdir)
            and _config_is_local_only(resolve_against_cwd(chdir or '.')))


_LOCK_PLATFORM = re.compile(r'-platform=[a-z0-9]+_[a-z0-9]+')
_LOCK_PROVIDER = re.compile(r'[a-z0-9.-]+(/[a-z0-9._-]+){1,2}')


def _providers_lock_is_safe(args):
    """`providers lock` downloads provider checksums from the registry for the named
    platforms and writes `.terraform.lock.hcl` into the `-chdir` folder: the file
    `init -backend=false` already writes, tracked in Git, so a checkout undoes it.
    It touches no state, backend or cloud resource and runs no provider code.

    Only `-no-color`, `-chdir`, `-platform=<os>_<arch>` and provider addresses
    (`hashicorp/google`) pass, and the `-chdir` folder must pass `_writable_target`,
    as for `init`. The other forms prompt: `-fs-mirror` and `-net-mirror` read
    providers from a folder or host this can't check, `-enable-plugin-cache` and
    any unreviewed flag change what is fetched, and a variable, brace group or glob
    in `-chdir` is expanded to a place this can't see."""
    chdirs = [a.partition('=')[2] for a in args if a.startswith('-chdir=')]
    rest = [a for a in args if not a.startswith('-chdir=')
            and a not in ('providers', 'lock', '-no-color')]
    return (all(_LOCK_PLATFORM.fullmatch(a) or _LOCK_PROVIDER.fullmatch(a) for a in rest)
            and _writable_target('.', chdirs[-1] if chdirs else ''))


def _writable_target(target, chdir):
    """Terraform resolves a relative path against -chdir. A variable, brace group
    or glob in either is expanded by the shell to a place this can't see, so it
    doesn't pass."""
    if not target or re.search(r'[$`%{}*?\[]', chdir + target):
        return False
    path = os.path.normpath(os.path.join(chdir, target))
    return is_path_within_cwd(path) or is_in_trusted_location(path)


def _terraform_guard(words, args):
    """Veto `providers mirror` (it writes provider binaries to any folder), a
    `providers lock` that fails `_providers_lock_is_safe`, `show -json` (which
    prints sensitive values), output files outside the working directory and
    .tmp/, and any `init` that neither asks for `-help` nor passes
    `_init_is_safe`.

    `fmt` rewrites whitespace in the .tf files of the folders or files it names,
    so it passes when each one (the `-chdir` folder when none is named) is in the
    working directory or a trusted location, where Git keeps the original. A dash
    word after the first file or folder is unreviewed and prompts."""
    if words[0] == 'init':
        return '-help' in args or _init_is_safe(args)
    if words[0] == 'apply':
        return _apply_is_safe(args)
    if words[0] == 'show' and '-json' in args:
        return False
    if words[0] == 'providers' and 'mirror' in words:
        return False
    if words[0] == 'providers' and 'lock' in words:
        return _providers_lock_is_safe(args)
    chdir = ''
    targets = []
    if words[0] == 'fmt':
        # Flag parsing stops at the first directory or file argument, so a dash
        # word after it names a file and is unreviewed.
        after = args[args.index('fmt') + 1:]
        leading = list(itertools.takewhile(lambda a: a.startswith('-'), after))
        files = after[len(leading):]
        if any(a.startswith('-') for a in files):
            return False
        targets = [] if {'-check', '-write=false'} & set(leading) else (files or ['.'])
    for i, arg in enumerate(args):
        name, eq, value = arg.partition('=')
        if name == '-chdir':
            chdir = value
        elif name in _PLAN_FILE_FLAGS:
            targets.append(value if eq else ''.join(args[i + 1:i + 2]))
    return all(_writable_target(target, chdir) for target in targets)


def _spec(trusted, value_flags=frozenset(), bare_flags=frozenset(), **rules):
    return {'nested': True, 'trusted': trusted, 'value_flags': value_flags,
            'bare_flags': bare_flags, **rules}


TERRAFORM_SPEC = _spec(
    TERRAFORM_TRUSTED,
    _flags('-chdir -out -generate-config-out -var -var-file -target -replace -lock-timeout '
           '-parallelism -state -id -platform'),
    _flags('-auto-approve -check -recursive -diff -write=false -no-color -json -compact-warnings '
           '-detailed-exitcode -destroy -refresh-only -refresh=false -lock=false -input=false '
           '-backend=false -get=false -lockfile=readonly -version --version -help --help -h'),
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
