#!/usr/bin/env bash
# Build every deliverable of the QEDRA film from source. Outputs go to film/out/ (git-ignored).
#   film/build.sh                 everything
#   URL=https://example.com film/build.sh   puts a verified URL on the end card instead of the placeholder
# Needs: node 22, ffmpeg, python with numpy+scipy (PY=...), the narration in assets/vo/.
set -euo pipefail
cd "$(dirname "$0")"
PY="${PY:-python3}"
JOBS="${JOBS:-4}"
O=out
mkdir -p "$O/parts" "$O/audio" "$O/deliver"
URLARG=()
[ -n "${URL:-}" ] && URLARG=(--url "$URL")

# render <name> <W> <H> <scale> <extra flags...>: whole film split across $JOBS processes, then joined
render() {
  local name=$1 W=$2 H=$3 sc=$4; shift 4
  local step; step=$(python3 -c "print(75/$JOBS)")
  local pids=()
  for i in $(seq 0 $((JOBS - 1))); do
    local a b
    a=$(python3 -c "print(round($i*$step*24)/24)"); b=$(python3 -c "print(75 if $i==$JOBS-1 else round(($i+1)*$step*24)/24)")
    node src/render.mjs --w "$W" --h "$H" --scale "$sc" --from "$a" --to "$b" --crf 14 --threads 1 \
      --out "$O/parts/$name.$i.mp4" "$@" "${URLARG[@]}" 2> "$O/parts/$name.$i.log" &
    pids+=($!)
  done
  for p in "${pids[@]}"; do wait "$p"; done
  : > "$O/parts/$name.txt"
  for i in $(seq 0 $((JOBS - 1))); do echo "file '$PWD/$O/parts/$name.$i.mp4'" >> "$O/parts/$name.txt"; done
  ffmpeg -v error -y -f concat -safe 0 -i "$O/parts/$name.txt" -c copy "$O/parts/$name.mp4"
}

# 1. sound: narration stem, music+effects stem, mix
"$PY" audio/score.py
ffmpeg -v error -y -i "$O/audio/mix.wav" -af loudnorm=I=-14:TP=-1:LRA=11 -ar 48000 "$O/audio/mix_-14LUFS.wav"

# 2. pictures
render master 1920 1080 2
render captioned 1920 1080 2 --captions
render vertical 1080 1920 1 --captions
render hero 1920 1080 1 --notext
node -e "import('./src/film.mjs').then(m=>process.stdout.write(m.srt()))" > "$O/deliver/QEDRA_captions_en.srt"

D="$O/deliver"
AAC=(-c:a aac -b:a 320k -ar 48000)
# 3. masters
ffmpeg -v error -y -i "$O/parts/master.mp4" -i "$O/audio/mix_-14LUFS.wav" -map 0:v -map 1:a -c:v copy "${AAC[@]}" \
  -movflags +faststart "$D/QEDRA_TheAgeOfAutonomousAI_75s_4K_master_clean.mp4"
ffmpeg -v error -y -i "$O/parts/captioned.mp4" -i "$O/audio/mix_-14LUFS.wav" -map 0:v -map 1:a -c:v copy "${AAC[@]}" \
  -movflags +faststart "$D/QEDRA_TheAgeOfAutonomousAI_75s_4K_master_captioned.mp4"
cp "$O/audio/vo.wav" "$D/QEDRA_75s_voiceover_master_48k.wav"
cp "$O/audio/me.wav" "$D/QEDRA_75s_music_and_effects_master_48k.wav"

# cut <video> <out> <scale WxH> <segments "a-b[:me]" ...>: joins master segments with short audio crossfades.
# A segment marked :me uses music+effects only (no narration), for a teaser beat that cuts mid-sentence.
cut() {
  local src=$1 out=$2 size=$3; shift 3
  local inputs=() filt="" n=0 vl="" al=""
  for seg in "$@"; do
    local range=${seg%%:*} kind=mix
    [[ "$seg" == *":me" ]] && kind=me
    local a=${range%-*} b=${range#*-}
    local aud="$O/audio/mix_-14LUFS.wav"
    [ "$kind" = me ] && aud="$O/audio/me.wav"
    inputs+=(-ss "$a" -to "$b" -i "$src" -ss "$a" -to "$b" -i "$aud")
    filt+="[$((2*n)):v]scale=$size:flags=lanczos,setsar=1,fps=24,format=yuv420p,fade=t=in:st=0:d=0.12,fade=t=out:st=$(python3 -c "print(round($b-$a-0.12,3))"):d=0.12[v$n];"
    filt+="[$((2*n+1)):a]aformat=sample_rates=48000:channel_layouts=stereo,afade=t=in:st=0:d=0.04,afade=t=out:st=$(python3 -c "print(round($b-$a-0.06,3))"):d=0.06[a$n];"
    vl+="[v$n][a$n]"
    n=$((n+1))
  done
  ffmpeg -v error -y "${inputs[@]}" -filter_complex "${filt}${vl}concat=n=$n:v=1:a=1[v][a]" -map "[v]" -map "[a]" \
    -c:v libx264 -preset slow -crf 16 -pix_fmt yuv420p "${AAC[@]}" -movflags +faststart "$out"
}

# 4. cut-downs
cut "$O/parts/captioned.mp4" "$D/QEDRA_30s_X_1080p_captioned.mp4" 1920:1080 15.4-30.0 30.5-39.6 68.0-75.0
cut "$O/parts/master.mp4" "$D/QEDRA_15s_teaser_1080p.mp4" 1920:1080 0.3-6.4 35.6-37.6:me 68.0-75.0
cut "$O/parts/vertical.mp4" "$D/QEDRA_42s_vertical_1080x1920_captioned.mp4" 1080:1920 15.4-30.0 30.5-43.0 43.2-50.8 68.0-75.0

# 5. website hero: silent, textless loop of the environment (dips to black at the loop point)
ffmpeg -v error -y -ss 1.5 -to 14.6 -i "$O/parts/hero.mp4" -vf "fade=t=in:st=0:d=0.8,fade=t=out:st=12.3:d=0.8" -an \
  -c:v libx264 -preset slow -crf 20 -pix_fmt yuv420p -movflags +faststart "$D/QEDRA_website_hero_loop_1080p_silent.mp4"
ffmpeg -v error -y -ss 9.0 -i "$O/parts/hero.mp4" -frames:v 1 -q:v 2 "$D/QEDRA_website_hero_poster.jpg"

# 6. thumbnails (4K stills straight from the renderer)
node src/preview.mjs "$O/stills" 1920 1080 2 29.4 37.0 74.6
cp "$O/stills/t029.40.png" "$D/QEDRA_thumbnail_reveal_3840x2160.png"
cp "$O/stills/t037.00.png" "$D/QEDRA_thumbnail_deny_3840x2160.png"
cp "$O/stills/t074.60.png" "$D/QEDRA_endcard_3840x2160.png"
ffmpeg -v error -y -i "$D/QEDRA_thumbnail_reveal_3840x2160.png" -vf scale=1280:720:flags=lanczos "$D/QEDRA_thumbnail_1280x720.jpg"
ls -la "$D"
