"""ffmpeg's `new_file_output` key: a new media file in a trusted destination."""
import pytest

from safe_compounds import config, rules

SAVE = 'ffmpeg -hide_banner -loglevel error -n -t 9 -i .tmp/a.mp3 -c copy -metadata title="A (b)" "{dest}/A\'s file.mp3"'


@pytest.fixture
def dest(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    folder = tmp_path / "documents"
    folder.mkdir()
    monkeypatch.setattr(config, "_CONFIG", {**config._DEFAULTS, "trusted_destination_dirs": [str(folder)]})
    return folder.as_posix()


@pytest.mark.parametrize("command", [
    SAVE,
    'ffmpeg -i .tmp/a.mp4 -vn -n "{dest}/a.m4a"',
    'ffmpeg -n -i .tmp/a.mp4 -c:v libx264 -crf 23 -b:a 128k "{dest}/a.mp4"',
])
def test_new_media_file_passes(dest, command):
    assert rules.rule_allows("ffmpeg", command.format(dest=dest))


@pytest.mark.parametrize("command", [
    'ffmpeg -i .tmp/a.mp3 "{dest}/a.mp3"',
    'ffmpeg -y -n -i .tmp/a.mp3 "{dest}/a.mp3"',
    'ffmpeg -n -non -i .tmp/a.mp3 "{dest}/a.mp3"',
    'ffmpeg -n -non:a -i .tmp/a.mp3 "{dest}/a.mp3"',
    'ffmpeg -i .tmp/a.mp3 -metadata -n "{dest}/a.mp3"',
    'ffmpeg -n -i .tmp/a.mp3 -progress "{dest}/a.mp3"',
    'ffmpeg -n -i .tmp/a.mp3 -c "{dest}/a.mp3"',
    'ffmpeg -n -i .tmp/a.mp4 -f image2 -metadata -i -vn "{dest}/a.mp3"',
    'ffmpeg -n -i .tmp/a.mp4 -f:v image2 "{dest}/a.mp3"',
    'ffmpeg -n -i .tmp/a.mp3 -vf metadata=print "{dest}/a.mp4"',
    'ffmpeg -n -i .tmp/a.mp3 "{dest}/a%d.mp3"',
    'ffmpeg -n -i .tmp/a.mp4 "{dest}/a.jpg"',
    'ffmpeg -n -i .tmp/a.mp4 "{dest}/a.m3u8"',
    'ffmpeg -n {{-y,-an}} -i .tmp/a.mp3 "{dest}/a.mp3"',
    'ffmpeg -n `echo -y` -i .tmp/a.mp3 "{dest}/a.mp3"',
    'ffmpeg -n -i "{dest}/a.mp3" .tmp/a.mp3',
    'ffmpeg -n -i .tmp/a.mp3 "{dest}/a.mp3" "{dest}/b.mp3"',
    'ffmpeg -n -i .tmp/a.mp3 "{dest}/../a.mp3"',
    'ffmpeg -n "{dest}/a.mp3"',
    'ffmpeg -n -i .tmp/a.mp3 -t ?[ty]* "{dest}/a.mp3"',
])
def test_other_forms_stay_refused(dest, command):
    assert not rules.rule_allows("ffmpeg", command.format(dest=dest))


@pytest.mark.parametrize("output", ["md5:x/../a.mp3", "crypto:elsewhere.mp3"])
def test_protocol_output_stays_refused(dest, monkeypatch, output):
    """With the working directory inside the destination, a prefixed name reads as a file there."""
    monkeypatch.chdir(dest)
    assert not rules._is_new_file_output(["-n", "-i", "a.mp3", output], rules.load_rules()["ffmpeg"]["new_file_output"])
