import pytest

from safe_compounds import ai
from safe_compounds.approve import check_shell_keyword, is_segment_trusted
from safe_compounds.cloud import CLOUD_SPECS
from safe_compounds.trust import SHELL_BUILTINS, TRUSTED_COMMANDS

# The learned store on a real machine can hold these names; the rules must win.
TRUSTED = SHELL_BUILTINS | TRUSTED_COMMANDS | set(CLOUD_SPECS) | {'time'}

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
    'gcloud logging read "severity>=ERROR" --limit 5',
    'gcloud projects delete --help',
    'gcloud.cmd projects list',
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
    'timeout 60 tofu plan',
    'env -u FOO docker ps',
    'timeout .5 kubectl get pods',
    'terraform -chdir=infra plan -out=tfplan',
    'tofu fmt -write=false',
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
    'tofu init',
    'tofu fmt',
    'tofu output -raw password',
    'tofu show -json tfplan',
    'tofu plan -show-sensitive',
    'tofu plan -out=/etc/tfplan',
    'tofu providers lock',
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
    'tofu fmt check',
    'tofu fmt -write=false -write=true',
    'terraform -chdir=/c/Users/me/other plan -out=main.tf',
    'tofu plan -json-into=/etc/x',
    'tofu plan -out=.tmp/../../../somewhere/file',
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
    'tofu fmt main.tf -check',
]


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.setattr(ai, 'call_ai', lambda *a, **k: pytest.fail('cloud rules must not ask the AI'))


@pytest.mark.parametrize('command', APPROVED)
def test_looking_is_approved(command):
    assert is_segment_trusted(command, TRUSTED) is True


@pytest.mark.parametrize('command', PROMPTED)
def test_changes_and_secret_reads_prompt(command):
    assert is_segment_trusted(command, TRUSTED) is False


@pytest.mark.parametrize('body, expected', [('echo hi\n', True), ('docker rm web\n', False)])
def test_a_batch_file_with_a_tool_name_is_read(tmp_path, monkeypatch, body, expected):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'docker.cmd').write_text(body, encoding='utf-8')
    assert is_segment_trusted('./docker.cmd ps', TRUSTED) is expected


def test_a_shell_keyword_does_not_trust_the_tool_behind_it():
    assert check_shell_keyword('if', 'if tofu destroy', TRUSTED) is False


def test_cloud_names_are_not_trusted_by_name():
    assert not TRUSTED_COMMANDS & set(CLOUD_SPECS)
