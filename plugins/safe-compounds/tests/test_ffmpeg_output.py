"""Where ffmpeg may write: its output, and every path inside an option's value."""
import pytest

from safe_compounds import config, rules
from safe_compounds.approve import is_segment_trusted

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
    assert not rules._is_new_file_output(["-n", "-i", "a.mp3", output], rules.load_rules()["ffmpeg"]["new_file_output"], ["-n"])


@pytest.mark.parametrize("args", [
    '-i a.mp4 -vf scale=1280:-1 b.mp4',
    '-i a.mp4 -vf "scale=trunc(iw/2)*2:trunc(ih/2)*2,fps=30/1" b.mp4',
    '-i a.mp4 -vf "trim=0:5,setpts=PTS-STARTPTS" -af "volume=0.5,afade=t=in:d=1" b.mp4',
    '-i a.mp4 -i b.png -filter_complex "[0:v][1:v]overlay=(W-w)/2:(H-h)/2[o]" -map "[o]" -map 0:a? c.mp4',
    '-i a.mp4 -vf "select=\'not(mod(n\\,10))\'" -preset fast .tmp/f%03d.png',
    '-i a.mp4 -vf "metadata=print:file=.tmp/m.txt" -f null -',
    '-i a.mp4 -vf "subtitles=\'{repo}/.tmp/a.srt\'" b.mp4',
    '-i a.mp4 -metadata title="Live / Studio" b.mp4',
    '-i a.mp4 "{repo}/my clips/b.mp4"',
    '-i a.mp4 -vf "drawtext=text=\'%{{localtime\\:%H\\:%M}}\'" b.mp4',
    '-i a.mp4 -map 0:v:0 -map 0:a -map -0:s? b.mp4',
    '-i a.mp4 -map 0 -f tee "a.mkv|[f=mp4].tmp/b.mp4"',
    '-i {repo}/a.mp4 -c:v libx264 -x264-params pass=1:stats=.tmp/s b.mp4',
])
def test_paths_in_values_inside_pass(dest, tmp_path, args):
    repo = (tmp_path / "repo").as_posix().replace(":", "\\:" if "subtitles" in args else ":")
    assert rules.rule_allows("ffmpeg", "ffmpeg " + args.format(repo=repo))


@pytest.mark.parametrize("args", [
    '-i a.mp4 -vf metadata=print:file=../x.txt -f null -',
    '-i a.mp4 -vf metadata=print:file=/Users/x.txt -f null -',
    '-i a.mp4 -vf "metadata=print:file=C\\:/Users/x.txt" -f null -',
    '-i a.mp4 -vf "metadata=print:file=C\\\\\\:/Users/x.txt" -f null -',
    '-i a.mp4 -vf "metadata=print:file=.\\./x.txt" -f null -',
    '-i a.mp4 -vf "metadata=print:file=.\'.\'/x.txt" -f null -',
    '-i a.mp4 -vf "metadata=print:file=\'..\\x.txt\'" -f null -',
    '-i a.mp4 -vf "metadata=print:a:b:same_str:1:../x.txt" -f null -',
    '-i a.mp4 -vf "metadata=print:/file=name.txt" -f null -',
    '-i a.mp4 -af ametadata=print:file=../x.txt -f null -',
    '-i a.mp4 -filter_complex "[0:v]metadata=print:file=../x.txt[o]" -map "[o]" -f null -',
    '-i a.mp4 -i b.mp4 -lavfi ssim=stats_file=../x.txt -f null -',
    '-f lavfi -i "testsrc,metadata=print:file=../x.txt" -f null -',
    '-i a.mp4 Q:x.mp4',
    '-i a.mp4 -f mp4 Q:out',
    '-i a.mp4 "Q:my clip.mp4"',
    '-i a.mp4 -f tee "a.mkv|Q:out"',
    '-i a.mp4 -vf "metadata=print:file=\'Q:out\'" -f null -',
    '-i a.mp4 .{.,}/../x.mp4',
    '-i a.mp4 {/c/Users/x.mp4,b.mp4}',
    '-i a.mp4 -f mp4 file:Q:out',
    '-i a.mp4 -f tee "a.mkv|file:Q:out"',
    '-i a.mp4 -vf "metadata=print:file=Q\'\\:x.txt\'" -f null -',
    '-i a.mp4 -f mp4 tcp:example.com:80',
    '-i a.mp4 -f tee "a.mkv|[f=flv]rtmp:example.com/live"',
    '-i a.mp4 -vf zmq,curves=vintage -f null -',
    '-i a.mp4 -vf "send\\cmd=c=\'1 curves plot ../x\',curves=vintage" -f null -',
    '-f lavfi -graph_file g.txt -i x -f null -',
    '-i a.mp4 -vf "sendcmd=c=\'1 curves plot ../x\',curves=vintage" -f null -',
    '-i a.mp4 -vf "metadata=print:file=Q\\:x.txt" -f null -',
    '-i a.mp4 https://example.com/live',
    '-i a.mp4 "$HOME/x.mp4"',
    '-i a.mp4 -map 0 -f tee "a.mkv|../x.mkv"',
    '-i a.mp4 -map 0 -f tee "[f=matroska]../x"',
    '-i a.mp4 -x264-params pass=1:stats=../x -f null -',
    '-i a.mp4 -/vf graph.txt -f null -',
    '-i a.mp4 -filter_script:v graph.txt -f null -',
    '-i a.mp4 -filter_complex_script graph.txt -f null -',
    '-i a.mp4 -fpre a.ffpreset b.mp4',
    '-dump_attachment:t "" -i a.mkv',
])
def test_paths_in_values_outside_stay_refused(dest, args):
    assert not rules.rule_allows("ffmpeg", "ffmpeg " + args)


@pytest.mark.parametrize("args, passes", [
    ('-i {out} .tmp/a.mp3', True),
    ('-y -loglevel error -i {out} -vf scale=-2:720 .tmp/a.mp4', True),
    ('-ss 46 -i {out} -t 30 .tmp/a.mp4', True),
    ('-f lavfi -i anullsrc -re -i {out} -shortest .tmp/a.mp4', True),
    ('-f lavfi -i "testsrc,metadata=print:file=a/../../video.mp4" -f null -', False),
    ('-i {out}.missing .tmp/a.mp3', False),
    ('-y -i a.mp4 {out}', False),
    ('-y -i a.mp4 -metadata -i {out}', False),
    ('-y -i {out} {out}', False),
])
def test_an_existing_input_is_read_anywhere(dest, tmp_path, args, passes):
    """The word after `-i` is an input unless `-i` is itself an option's value."""
    out = tmp_path / "video.mp4"
    out.write_text("")
    assert rules.rule_allows("ffmpeg", "ffmpeg " + args.format(out=out.as_posix())) is passes


def test_a_credential_input_prompts(dest, monkeypatch):
    monkeypatch.setattr(rules, "file_exists", lambda path: True)
    assert not rules.rule_allows("ffmpeg", "ffmpeg -f data -i ~/.aws/credentials -c copy -f data .tmp/k")


@pytest.mark.parametrize("args", ['-i {out}.avs .tmp/a.mp4', '-f avisynth -i {out} .tmp/a.mp4'])
def test_a_script_input_prompts(dest, tmp_path, args):
    out = tmp_path / "x"
    out.write_text("")
    (tmp_path / "x.avs").write_text("")
    assert not rules.rule_allows("ffmpeg", "ffmpeg " + args.format(out=out.as_posix()))


def test_a_network_input_is_never_looked_up(dest, monkeypatch):
    monkeypatch.setattr(rules, "file_exists", lambda path: pytest.fail("asked a server"))
    assert not rules.rule_allows("ffmpeg", "ffmpeg -i //host/share/a.mp4 .tmp/a.mp4")


def test_a_refused_call_prompts():
    assert rules.prompts_when_refused("ffmpeg")


@pytest.mark.parametrize("args, passes", [
    ('-v error -show_format -of json /elsewhere/a.mp4', True),
    ('-show_entries format=duration https://example.com/a.mp4', True),
    ('-f lavfi -i "color=d=1,metadata=print:file=.tmp/x"', True),
    ('-show_format -o .tmp/r.txt a.mp4', True),
    ('-f lavfi -i "color=d=1,metadata=print:file=../x"', False),
    ('-show_format -o ../x a.mp4', False),
    ('-show_format -o:v ../x a.mp4', False),
    ('-show_format -o file:../x a.mp4', False),
    ('-show_format -o tcp:example.com:80 a.mp4', False),
    ('-f lavfi -graph_file g.txt -i x', False),
    ('-/show_entries list.txt a.mp4', False),
    ('-f dshow -audio_device_save ../x -i audio=mic', False),
])
def test_ffprobe_reads_anywhere_and_writes_inside(dest, monkeypatch, tmp_path, args, passes):
    monkeypatch.setenv("CLAUDE_CWD", str(tmp_path / "repo"))
    assert is_segment_trusted("ffprobe " + args, set()) is passes
