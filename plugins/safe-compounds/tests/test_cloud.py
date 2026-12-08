import pytest

from safe_compounds import ai, paths
from safe_compounds.approve import is_segment_trusted
from safe_compounds.cloud import CLOUD_SPECS
from safe_compounds.trust import SHELL_BUILTINS, TRUSTED_COMMANDS

# Config or settings.json on a real machine can trust these names; the rules must win.
TRUSTED = SHELL_BUILTINS | TRUSTED_COMMANDS | set(CLOUD_SPECS) | {'time'}

# Enough `..` to climb to the drive root from any checkout. A shorter climb can
# land inside an enclosing repo, as from a worktree nested in one, which is a
# trusted location.
ABOVE_ANY_REPO = '../' * 20

APPROVED = [
    'gcloud',
    'gcloud --version',
    'gcloud version',
    'gcloud help compute',
    'gcloud projects list',
    'gcloud --project demo compute instances list',
    'gcloud compute instances describe web-1 --zone us-central1-a',
    'gcloud beta run services list --format=json',
    'gcloud config get-value project',
    'gcloud projects get-iam-policy demo',
    'gcloud essential-contacts list --project=demo',
    'gcloud essential-contacts describe c1 --project=demo',
    'gcloud logging read "severity>=ERROR" --limit 5',
    'gcloud projects delete --help',
    '/usr/bin/gcloud projects list',
    'xargs -n1 grep -l kubectl',
    'xargs -I{} grep docker {}',
    'timeout --signal=KILL 60 docker ps',
    'aws ec2 describe-instances',
    'bq ls',
    'bq --project_id demo show dataset.table',
    'gsutil ls gs://bucket',
    'gsutil -m du gs://bucket',
    'az --version',
    'az account show',
    'az group list -o table',
    'az keyvault secret list --vault-name v',
    'aws --version',
    'aws s3 ls',
    'aws --profile dev ec2 describe-vpcs',
    'aws iam list-users',
    'aws sts get-caller-identity',
    'docker --version',
    'docker ps -a',
    'docker logs -f web',
    'docker image ls',
    'docker compose -f stack.yml ps',
    'docker run --help',
    'docker-compose logs web',
    'kubectl get pods -A',
    'kubectl -n prod get pods -o yaml',
    'kubectl get secrets',
    'kubectl describe pod web',
    'kubectl get pods -Ao yaml',
    'kubectl config view',
    'kubectl rollout status deployment/web',
    'kubectl cluster-info',
    'terraform -version',
    'terraform -chdir=infra plan',
    'terraform plan -out=tfplan',
    'tofu validate',
    'tofu fmt -check -recursive',
    'tofu show tfplan',
    'tofu state list',
    'tofu providers',
    'tofu workspace list',
    'tofu init -backend=false',
    'tofu init',
    'tofu init -input=false',
    'tofu -chdir=.tmp/schema init -no-color',
    'tofu -chdir=infra init -backend=false -input=false',
    'terraform init -backend=false -no-color -json -compact-warnings -get=false -lockfile=readonly',
    'tofu init -help',
    'timeout 60 tofu plan',
    'env -u FOO docker ps',
    'timeout .5 kubectl get pods',
    'terraform -chdir=infra plan -out=tfplan',
    'tofu fmt -write=false',
    'tofu fmt',
    'tofu fmt -no-color infra',
    'tofu -chdir=infra fmt -no-color infra',
    'tofu -chdir=infra fmt',
    'tofu fmt -recursive .',
    'gcloud auth list',
    'env timeout 5 docker ps',
    'command -v gcloud',
    'command -v docker',
    'xargs grep -l kubectl',
    'find . -name docker -exec grep -l x {} +',
    'if docker ps',
]

PROMPTED = [
    'gcloud projects delete example',
    'gcloud essential-contacts delete c1 --project=demo',
    'gcloud essential-contacts create --email=a@example.com --project=demo',
    'gcloud essential-contacts send-test-message c1 --project=demo',
    'gcloud projects delete list',
    'gcloud compute instances delete web-1 --quiet',
    'gcloud compute ssh list',
    'gcloud --unknown list projects delete example',
    'gcloud sql instances delete prod-db --quiet',
    'gcloud projects add-iam-policy-binding p --member=user:x@example.com --role=roles/owner',
    'gcloud auth print-access-token',
    'gcloud auth application-default print-access-token',
    'gcloud secrets versions access latest --secret=api-key',
    'gcloud.cmd projects delete example',
    'GCLOUD projects delete example',
    '"C:/Program Files/Google/gcloud.cmd" projects delete example',
    'bq rm -r -f dataset',
    'bq query "DELETE FROM d.t WHERE true"',
    'gsutil rm -r gs://bucket',
    'az group delete --name prod --yes',
    'az account get-access-token',
    'az keyvault secret show --name n --vault-name v',
    'aws s3 rb s3://bucket --force',
    'aws secretsmanager get-secret-value --secret-id x',
    'aws cognito-idp describe-user-pool-client --user-pool-id p',
    'docker system prune -a -f --volumes',
    'docker run --rm -v /c/Users/me:/h alpine rm -rf /h',
    'docker run alpine ls --help',
    'docker compose down -v',
    'docker --context ps rm web',
    'docker.exe rm web',
    'docker-compose down',
    'kubectl delete namespace prod',
    'kubectl --context get delete pod web',
    'kubectl get secret api -o yaml',
    'kubectl get secrets -ojson',
    'kubectl config view --raw',
    'kubectl get --raw /api/v1/namespaces/default/secrets/api',
    'kubectl cluster-info dump --output-directory=/tmp/x',
    'kubectl exec web -- sh',
    'psql',
    'psql --version',
    'psql -c "DROP DATABASE app"',
    'terraform destroy -auto-approve',
    'terraform apply',
    'tofu destroy -auto-approve',
    'tofu init -backend=false -backend=true',
    'tofu init -backend=false -upgrade',
    'tofu init -backend=false -migrate-state',
    'tofu init -backend=false -reconfigure',
    'tofu init -backend=false -force-copy',
    'tofu init -backend=false -backend-config=prod.hcl',
    'tofu init -backend=false -from-module=git::https://example.com/m.git',
    'tofu init -backend=false -plugin-dir=plugins',
    'tofu init -backend=false -var source=x',
    'tofu init -backend=false -var-file=x.tfvars',
    'tofu init -backend=false -json-into=out.json',
    'tofu init -backend=false other-dir',
    'tofu -chdir=/etc/infra init -backend=false',
    f'tofu -chdir={ABOVE_ANY_REPO}sibling init -backend=false',
    'tofu fmt /etc/infra',
    'tofu -chdir=/etc/infra fmt',
    'tofu fmt ../../../../../../../etc',
    'tofu fmt $DIR',
    'tofu fmt infra/*',
    'tofu fmt infra -recursive',
    'tofu output -raw password',
    'tofu show -json tfplan',
    'tofu plan -show-sensitive',
    'tofu plan -out=/etc/tfplan',
    'tofu providers lock -fs-mirror=some/dir',
    'tofu providers mirror some/dir',
    'tofu state pull',
    'tofu state rm aws_s3_bucket.b',
    'timeout 600 tofu destroy -auto-approve',
    'env FOO=1 timeout 5 docker rm web',
    'xargs docker rm',
    'xargs docker',
    'command gcloud projects delete example',
    'find . -exec docker rm {} +',
    'time kubectl delete pod web',
    'xargs -rn 1 docker rm',
    'xargs --max-args 1 docker rm',
    'timeout -vs KILL 60 tofu destroy',
    'timeout .5 kubectl delete pod web',
    'env -S "docker rm x"',
    'env --split-string="docker rm x"',
    'find . -exec env docker rm -f web {} +',
    'find . -exec timeout 60 tofu destroy -auto-approve {} +',
    'xargs env kubectl get',
    'xargs nice tofu plan',
    'kubectl get secrets -Ao yaml',
    'kubectl get secrets -Aojson',
    'kubectl get secrets --v=8',
    'kubectl get pods -v 9',
    'kubectl describe secret api',
    'gcloud auth describe user@example.com',
    'aws appsync list-api-keys --api-id x',
    'aws s3 ls --endpoint-url https://other.example',
    'aws s3 ls --endpoint-url=https://other.example',
    'kubectl get pods --server=https://other.example',
    'kubectl get pods -shttps://other.example',
    'kubectl get pods --kubeconfig other.yaml',
    'docker -H tcp://other.example ps',
    'tofu fmt -write=false -write=true',
    'terraform -chdir=/c/Users/me/other plan -out=main.tf',
    'tofu plan -json-into=/etc/x',
    f'tofu plan -out=.tmp/{ABOVE_ANY_REPO}somewhere/file',
    'env AWS_ENDPOINT_URL=https://other.example aws sts get-caller-identity',
    'env DOCKER_HOST=tcp://other:2375 docker ps',
    'KUBECONFIG=x.yaml kubectl get pods',
    "env -S'docker rm -f web'",
    'env find . -exec docker rm {} +',
    'env /usr/bin/timeout 5 docker rm web',
    'timeout 60 find . -exec tofu destroy -auto-approve ;',
    'env -C /c/Users/me/other terraform plan -out=main.tf',
    'kubectl get pods -As https://other.example',
    'aws s3 ls --endpoint=https://other.example',
    'bq -api=https://other.example ls',
    'bq --bigqueryrc=x ls',
    'docker --config=./x compose ps',
    'aws ec2 describe-vpn-connections',
    'aws cognito-idp describe-identity-provider --user-pool-id p',
    'aws lambda list-functions',
    'kubectl config view --flatten',
    'kubectl logs -fs https://other.example web',
    'kubectl logs -f -s https://other.example web',
    'kubectl get pods --profile=cpu --profile-output=/c/Users/me/.bashrc',
    'bq --apilog=/c/Users/me/.bashrc ls',
    'bq --proxy_address=other.example --proxy_port=8080 ls',
    'gcloud projects list --access-token-file=other.txt',
    'gcloud projects list --log-http',
    'aws sts get-caller-identity --debug',
    'aws --e=https://other.example sts get-caller-identity',
    'kubectl get pods --vmodule=round_trippers=9',
    'if DOCKER_HOST=tcp://other:2375 timeout 5 docker rm -f web',
    'FOO=1 timeout 60 docker rm web',
    'KUBECONFIG=x env kubectl get pods',
    'env a.b=1 docker rm -f web',
    'env x-y=1 tofu destroy -auto-approve',
    'timeout 60 ./docker.cmd ps',
    'gcloud.cmd projects list',
    'timeout 60 gcloud.cmd projects list',
    'tofu fmt -write=false -write=1',
    'terraform fmt -check -check=0',
    'docker buildx inspect --bootstrap remote-builder',
    'if tofu destroy',
    'then docker rm web',
]


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.setattr(ai, 'call_ai', lambda *a, **k: pytest.fail('cloud rules must not ask the AI'))


@pytest.fixture(autouse=True)
def project_outside_trusted_locations(tmp_path, monkeypatch):
    """Any Git work tree is a trusted location, so from a checkout under
    .claude/worktrees/ a path that climbs out with `..` lands in the main
    checkout and is approved. Working from tmp_path keeps `..` untrusted: conftest moves the
    OS temp dir into its own folder inside tmp_path, and /tmp, where tmp_path
    sits on Linux, stops counting as a trusted temp root."""
    monkeypatch.setenv('CLAUDE_CWD', str(tmp_path))
    roots = paths.system_temp_roots
    monkeypatch.setattr(paths, 'system_temp_roots', lambda: [r for r in roots() if r[0] != '/tmp'])


@pytest.mark.parametrize('command', APPROVED)
def test_looking_is_approved(command):
    assert is_segment_trusted(command, TRUSTED) is True


@pytest.mark.parametrize('command', PROMPTED)
def test_changes_and_secret_reads_prompt(command):
    assert is_segment_trusted(command, TRUSTED) is False


LOCAL_CONFIG = '''
terraform {
  required_providers {
    random = { source = "hashicorp/random" }
  }
}
variable "keys" { type = list(string) }
# resource "google_x" "commented" {}
resource "terraform_data" "k" {
  for_each = toset(var.keys)
  input    = "} resource \\"google_x\\" \\"fake\\" {"
}
resource "random_id" "r" { byte_length = 2 }
'''

APPLY = 'tofu -chdir=.tmp/a apply -auto-approve -no-color -var \'keys=["x"]\''


def _config(tmp_path, text, name='main.tf'):
    folder = tmp_path / '.tmp' / 'a'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text)


def test_apply_of_local_only_config_is_approved(tmp_path):
    _config(tmp_path, LOCAL_CONFIG)
    assert is_segment_trusted(APPLY, TRUSTED) is True


@pytest.mark.parametrize('text', [
    'resource "google_workspace_user" "u" {}',
    'resource "terraform_remote_state" "u" {}',
    'data "external" "x" { program = ["x"] }',
    'provider "google" {}',
    'module "m" { source = "git::https://example.com/m" }',
    'terraform { backend "gcs" {} }',
    'terraform { cloud { organization = "o" } }',
    'terraform { required_providers { g = { source = "hashicorp/google" } } }',
    'resource "terraform_data" "t" { provisioner "local-exec" { command = "x" } }',
    'import { to = x.y\n id = "z" }',
    'resource "terraform_data" "t" {',
    '}',
])
def test_apply_of_other_config_prompts(tmp_path, text):
    _config(tmp_path, text)
    assert is_segment_trusted(APPLY, TRUSTED) is False


def test_apply_prompts_without_config_or_with_override(tmp_path):
    assert is_segment_trusted(APPLY, TRUSTED) is False
    _config(tmp_path, LOCAL_CONFIG)
    _config(tmp_path, '{}', 'x.tf.json')
    assert is_segment_trusted(APPLY, TRUSTED) is False


@pytest.mark.parametrize('command', [
    'tofu -chdir=.tmp/a apply -auto-approve tfplan',
    'tofu -chdir=.tmp/a apply -auto-approve -var-file=x.tfvars',
    'tofu -chdir=.tmp/a apply -auto-approve -target=terraform_data.k',
    'tofu -chdir=.tmp/a apply -auto-approve -state=/etc/s',
    'tofu -chdir=/etc/a apply -auto-approve',
])
def test_apply_other_forms_prompt(tmp_path, command):
    _config(tmp_path, LOCAL_CONFIG)
    assert is_segment_trusted(command, TRUSTED) is False


def test_cloud_names_are_not_trusted_by_name():
    assert not TRUSTED_COMMANDS & set(CLOUD_SPECS)
