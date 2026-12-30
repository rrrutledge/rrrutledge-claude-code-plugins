"""`docker exec` of psql in a local project's container (containers.py), with
Docker's answers replaced."""
import json

import pytest

from safe_compounds import containers, paths
from safe_compounds.cloud import CLOUD_SPECS, check_nested_segment

ENVIRONMENT = ['POSTGRES_USER=app', 'POSTGRES_DB=app_dev']


@pytest.fixture
def docker(tmp_path, monkeypatch):
    """A fake Docker whose `state` a test edits."""
    (tmp_path / '.git').mkdir()
    (tmp_path / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    state = {'endpoint': 'npipe:////./pipe/dockerDesktopLinuxEngine', 'env': list(ENVIRONMENT),
             'labels': {'com.docker.compose.project.working_dir': str(tmp_path)}}

    def answer(*args):
        if args[0] == 'context':
            return state['endpoint']
        return json.dumps({'Env': state['env'], 'Labels': state['labels']})

    monkeypatch.setattr(containers, '_docker', answer)
    monkeypatch.delenv('DOCKER_HOST', raising=False)
    monkeypatch.delenv('SAFE_COMPOUNDS_REMOTE', raising=False)
    paths.record_assigned_vars([])
    return state


def approved(command):
    return check_nested_segment(command, CLOUD_SPECS['docker'])


IN_SHELL = 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'


@pytest.mark.parametrize('command', [
    f"""docker exec db sh -c '{IN_SHELL} -c "\\d allowed_emails" -c "select * from allowed_emails"'""",
    'docker exec db sh -c "psql -U \\"\\$POSTGRES_USER\\" -d \\"\\$POSTGRES_DB\\" -c \\"insert into allowed_emails '
    "(id, email, created_at) values (gen_random_uuid(), 'pat@example.org', now() at time zone 'utc')\\\"\"",
    'docker exec db psql -U app -d app_dev -c "delete from t"',
    'docker exec -it db psql -U app app_dev -c "drop table t"',
    'docker exec db bash -c \'psql -v ON_ERROR_STOP=1 --csv -c "select 1"\'',
    """docker exec db psql -c "update u set hash = '$2b$12$abc' where id = 1\"""".replace('$', '\\$'),
    'docker exec db psql -c "\\dt" -c "\\x"',
    'docker exec db psql -l',
    'docker exec db sh -c \'psql -c "select *\nfrom t where tag = \'"\'"\'#1\'"\'"\'"\'',
    'docker exec --help',
])
def test_approves_the_local_database(docker, command):
    assert approved(command)


@pytest.mark.parametrize('command', [
    'docker --context prod exec db psql -c "select 1"',
    'docker -H tcp://other:2375 exec db psql -c "select 1"',
    'docker exec -e PGHOST=other db psql -c "select 1"',
    'docker exec db psql -h other -c "select 1"',
    'docker exec db psql -d postgresql://other/app -c "select 1"',
    'docker exec db psql -d "host=other" -c "select 1"',
    'docker exec db psql -c "select 1" app_dev app extra',
    'docker exec db psql -f seed.sql',
    'docker exec db psql -o out.txt -c "select 1"',
    'docker exec db psql',
    'docker exec db psql -c "\\! rm -rf /"',
    'docker exec db psql -c "\\d `id`"',
    'docker exec db psql -c "\\copy t to program \'sh\'"',
    'docker exec db psql -c "copy t to program \'sh\'"',
    'docker exec db psql -c "select dblink_exec(\'host=other\', \'delete from t\')"',
    'docker exec db psql -c "create server s foreign data wrapper postgres_fdw"',
    'docker exec db psql -c "alter system set archive_command = \'sh\'"',
    f'docker exec db sh -c \'{IN_SHELL} -c "select 1"; rm -rf /data\'',
    f'docker exec db sh -c \'{IN_SHELL} -c "select 1" | sh\'',
    f'docker exec db sh -c \'{IN_SHELL} -c "select $(id)"\'',
    'docker exec db sh -c \'psql -c "$SQL"\'',
    'docker exec db sh -c \'psql -c "select 1; $SQL"\'',
    "docker exec db sh -c \"psql -l -F #'\nrm -rf /data #'\"",
    """docker exec db sh -c "psql -c \\$'a\\\\'; rm -rf /data; #'\"""",
    'docker exec db psql -d "$UNSET_DATABASE_URL" -c "select 1"',
    'docker exec db rm -rf /var/lib/postgresql/data',
    'docker exec db sh -c "rm -rf /data"',
])
def test_prompts(docker, command):
    assert not approved(command)


@pytest.mark.parametrize('change', [
    {'endpoint': 'tcp://other:2375'},
    {'endpoint': 'ssh://me@other'},
    {'labels': {}},
    {'labels': None},
    {'env': ENVIRONMENT + ['PGHOST=other']},
    {'env': ['POSTGRES_USER=app', 'POSTGRES_DB=postgresql://other/app']},
])
def test_prompts_for_another_container_or_server(docker, change):
    docker.update(change)
    assert not approved(f"""docker exec db sh -c '{IN_SHELL} -c "select 1"'""")


def test_prompts_for_a_folder_outside_git(docker, tmp_path_factory):
    docker['labels'] = {'com.docker.compose.project.working_dir': str(tmp_path_factory.mktemp('plain'))}
    assert not approved('docker exec db psql -c "select 1"')


def test_prompts_when_the_command_points_docker_elsewhere(docker):
    paths.record_assigned_vars(['export DOCKER_HOST=tcp://other:2375'])
    assert not approved('docker exec db psql -c "select 1"')


def test_prompts_on_behalf_of_another_computer(docker, monkeypatch):
    monkeypatch.setenv('SAFE_COMPOUNDS_REMOTE', '1')
    assert not approved('docker exec db psql -c "select 1"')
