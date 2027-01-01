"""Subcommand rules for cloud, container, infrastructure, and database CLIs.

These tools reach live systems, so what is approved is looking (listing,
describing, logs, versions, help, viewing settings, and Terraform/OpenTofu
preview and validation, where a plan may write its output file inside the working
directory or .tmp/, and `fmt` may reformat files there too) and one local setup step that validation needs,
`init` in a working or trusted folder (`_init_is_safe` says which forms), plus
Terraform/OpenTofu `test` there when every `run` block plans (`_test_only_plans`). A local
project's own database is no live system, so `docker exec` may read and change it
(containers.py). Everything else
prompts, including reads that print a secret or token and `psql` run outside such a container. Both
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
  help_depth   - how many subcommand words may precede a trailing help flag
                 (`--help`, `-h`, or Terraform's `-help`, when in info_flags),
                 with no other flag; the tool prints usage and runs nothing.
                 Each word must be a plain lowercase name, since the shell can
                 expand `{--,}` or `$X` into `--`, which turns the help flag
                 into an ordinary argument
  guard        - callable(words, args) that can veto an approved path
  exec         - callable(segment) that approves an `exec` call the other keys
                 leave to prompt (containers.py)
"""
import itertools
import os
import re

from .containers import is_exec_safe
from .paths import is_in_trusted_location, is_null_device, is_path_within_cwd, local_script_path
from .shell import shell_tokenize
from .tofu_tests import every_run_plans

_EXECUTABLE_SUFFIX = re.compile(r'\.(exe|cmd|bat)$')
HELP_WORD = re.compile(r'[a-z][a-z0-9-]*')
_SHELL_EXPANDS = re.compile(r'[$`%{}*?\[]')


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
    `cluster-info dump`, which writes files. A resource type the shell fills in
    counts as `secret`, and a word after `cluster-info` that it fills in counts
    as `dump`. In the `type/name` form each word names its own type."""
    filled_in = _SHELL_EXPANDS.search(''.join(words[1:] if '/' in ''.join(words[1:2]) else words[1:2]))
    if words[0] == 'cluster-info':
        return 'dump' not in words and not filled_in
    if not filled_in and not any('secret' in a.lower() for a in args):
        return True
    if words[0] == 'describe':
        return False
    return not (words[0] == 'get' and any(_OUTPUT_FLAG.match(a) for a in args))


# ----------------------------------------------------- terraform / tofu --------
TERRAFORM_TRUSTED = {
    'version', 'validate', 'plan', 'show', 'graph', 'help', 'fmt', 'providers', 'state list',
    'workspace list', 'workspace show', 'init', 'test',
}
_OUTPUT_FILE_FLAGS = ('-out', '-generate-config-out', '-json-into', '-junit-xml')
# Real flags that `-help` leaves out. blocks.json blocks them on `plan`.
TOFU_STATE_WRITE_FLAGS = ('-state-out', '-backup')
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
    if not target or _SHELL_EXPANDS.search(chdir + target):
        return False
    path = os.path.join(chdir, target)
    return is_path_within_cwd(path) or is_in_trusted_location(path)


def _test_only_plans(words, args, chdir, test_directories):
    """`test` passes when it creates nothing: every test file it would load, in
    the `-chdir` folder, its `tests` folder and any `-test-directory`, has only
    `run` blocks that plan (`tofu_tests.py`). Each folder must pass
    `_writable_target`, since the configuration and test files in it are code.

    Anything that could make tofu load a folder other than the ones read prompts:
    a second positional word; a variable, brace group or glob in any argument;
    `TF_CLI_ARGS` or `TF_CLI_ARGS_test`, which add arguments this can't see;
    `..` in a folder, which the OS resolves after following a link; and a rooted
    `-test-directory`, which OpenTofu joins under the `-chdir` folder."""
    if words != ['test'] or any(_SHELL_EXPANDS.search(a) for a in args):
        return False
    if os.environ.get('TF_CLI_ARGS') or os.environ.get('TF_CLI_ARGS_test'):
        return False
    if any(d.startswith(('/', '\\', '~')) or ':' in d for d in test_directories):
        return False
    if any('..' in d for d in (chdir, *test_directories)):
        return False
    directories = ['.', 'tests', *test_directories]
    if not all(_writable_target(directory, chdir) for directory in directories):
        return False
    folders = [local_script_path(os.path.join(chdir, directory)) for directory in directories]
    return None not in folders and every_run_plans(folders)


def _terraform_guard(words, args):
    """Veto a `test` that fails `_test_only_plans`, `providers mirror` (it writes provider binaries to any folder), a
    `providers lock` that fails `_providers_lock_is_safe`, `show -json` (which
    prints sensitive values), any flag in `TOFU_STATE_WRITE_FLAGS`, output files outside
    the working directory and .tmp/ (/dev/null passes), and any `init` that neither asks for `-help`
    nor passes `_init_is_safe`. A `-help` beside a variable, brace group or glob
    doesn't count, for the reason `help_depth` in the module docstring gives.

    `fmt` rewrites whitespace in the .tf files of the folders or files it names,
    so it passes when each one (the `-chdir` folder when none is named) is in the
    working directory or a trusted location, where Git keeps the original. A dash
    word after the first file or folder is unreviewed and prompts."""
    if words[0] == 'init':
        asks_help = '-help' in args and not _SHELL_EXPANDS.search(''.join(args))
        return asks_help or _init_is_safe(args)
    if words[0] == 'show' and '-json' in args:
        return False
    if any(a.partition('=')[0] in TOFU_STATE_WRITE_FLAGS for a in args):
        return False
    if words[0] == 'providers' and 'mirror' in words:
        return False
    if words[0] == 'providers' and 'lock' in words:
        return _providers_lock_is_safe(args)
    chdir = ''
    targets, test_directories = [], []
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
        following = value if eq else ''.join(args[i + 1:i + 2])
        if name == '-chdir':
            chdir = value
        elif name in _OUTPUT_FILE_FLAGS and not is_null_device(following):
            targets.append(following)
        elif name == '-test-directory':
            test_directories.append(following)
    if words[0] == 'test' and not _test_only_plans(words, args, chdir, test_directories):
        return False
    return all(_writable_target(target, chdir) for target in targets)


def _spec(trusted, value_flags=frozenset(), bare_flags=frozenset(), **rules):
    return {'nested': True, 'trusted': trusted, 'value_flags': value_flags,
            'bare_flags': bare_flags, **rules}


TERRAFORM_SPEC = _spec(
    TERRAFORM_TRUSTED,
    _flags('-chdir -out -generate-config-out -var -var-file -target -replace -lock-timeout '
           '-parallelism -state -id -platform -filter -test-directory -deprecation -json-into '
           '-junit-xml') | frozenset(TOFU_STATE_WRITE_FLAGS),
    _flags('-check -recursive -diff -write=false -no-color -json -compact-warnings '
           '-concise -verbose -consolidate-errors -consolidate-warnings=false '
           '-detailed-exitcode -destroy -refresh-only -refresh=false -lock=false -input=false '
           '-backend=false -get=false -lockfile=readonly -version --version -help --help -h'),
    help_depth=2, info_flags=_flags('-version --version -help --help -h'), guard=_terraform_guard,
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
        info_flags=_flags('--version -v --help -h'), exec=is_exec_safe,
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
    # SQL can't be judged from the command line, so psql prompts; containers.py
    # says when `docker exec` may run it.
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
    if args[-1] in ('--help', '-h', '-help') and args[-1] in info_flags:
        preceding = args[:-1]
        if len(preceding) <= spec.get('help_depth', 1) and all(map(HELP_WORD.fullmatch, preceding)):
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
    if not tokens or '=' in tokens[0]:
        return False
    if tokens[1:2] == ['exec'] and 'exec' in spec and spec['exec'](seg):
        return True
    return check_nested_tokens(tokens, spec)
