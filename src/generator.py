# FILE: src/generator.py
# UPGRADE: Word-by-Word Captions + Corrupt Video Protection + FFmpeg Fix

import os
import time
import random
import requests
import asyncio
import edge_tts
from google import genai
from moviepy.editor import VideoFileClip, AudioFileClip, concatenate_videoclips, vfx, CompositeVideoClip, TextClip, ColorClip
from moviepy.config import change_settings
from PIL import ImageFont
from pathlib import Path
from pydub import AudioSegment
from gtts import gTTS
import json

# 👈 FIX 1: Force MoviePy to use the system's FFmpeg
os.environ["IMAGEIO_FFMPEG_EXE"] = "/usr/bin/ffmpeg"

ASSETS_PATH = Path("assets")
FONT_FILE = ASSETS_PATH / "fonts/arial.ttf"

if os.name == 'posix':
    change_settings({"IMAGEMAGICK_BINARY": "/usr/bin/convert"})

def get_pixabay_video(query, video_type):
    pixabay_api_key = os.getenv("PIXABAY_API_KEY")
    if not pixabay_api_key: return None

    orientation = 'horizontal' if video_type == 'long' else 'vertical'
    clean_query = query.replace("$", "").replace("!", "").replace("?", "").replace("The ", "").strip()
    search_terms = [clean_query, "cinematic background", "abstract motion"]
    
    for term in search_terms:
        try:
            params = {"key": pixabay_api_key, "q": term, "video_type": "film", "orientation": orientation, "per_page": 3, "safesearch": "true"}
            response = requests.get("https://pixabay.com/api/videos/", params=params, timeout=10)
            data = response.json()
            
            if data.get('hits') and len(data['hits']) > 0:
                # 👈 FIX 2: Loop through results and test them before accepting
                for video_hit in data['hits']:
                    video_url = video_hit['videos']['medium']['url']
                    video_path = f"output/temp_video_{random.randint(1000,9999)}.mp4"
                    
                    try:
                        with requests.get(video_url, stream=True, timeout=15) as r:
                            r.raise_for_status()
                            with open(video_path, 'wb') as f:
                                for chunk in r.iter_content(chunk_size=8192): f.write(chunk)
                        
                        # Test if the video is actually readable
                        test_clip = VideoFileClip(video_path)
                        test_clip.close()
                        print(f"  ✅ Downloaded valid video for '{term}'")
                        return video_path
                    except Exception as e:
                        print(f"  ⚠️ Corrupt video, trying next... ({e})")
                        if os.path.exists(video_path): os.remove(video_path)
                        continue # Try the next video in the list
        except Exception: pass
    return None

def text_to_speech(text, output_path):
    if not text or not text.strip(): text = "Next." 
    temp_mp3 = str(output_path).replace('.mp3', '_temp.mp3')
    wav_path = str(output_path.with_suffix('.wav'))
    
    success = False
    async def _gen(voice):
        await edge_tts.Communicate(text, voice).save(temp_mp3)

    for attempt in range(3):
        try:
            asyncio.run(_gen("en-US-AndrewNeural"))
            if os.path.exists(temp_mp3) and os.path.getsize(temp_mp3) > 1000:
                success = True; break
        except Exception: time.sleep(1)

    if not success:
        print("🔄 Falling back to Google TTS...")
        tts = gTTS(text=text, lang='en', slow=False)
        tts.save(temp_mp3)

    audio = AudioSegment.from_mp3(temp_mp3)
    audio.export(wav_path, format="wav", codec="pcm_s16le")
    os.remove(temp_mp3)
    return Path(wav_path)

def generate_lesson_content(lesson_title):
    with open("my_script.txt", "r", encoding="utf-8") as f:
        raw_text = f.read().strip()

    blocks = [b.strip() for b in raw_text.split("\n\n") if b.strip()]
    slides = []
    for block in blocks:
        lines = block.split("\n")
        slides.append({"title": lines[0].strip(), "content": " ".join(lines[1:]).strip()})

    try:
        client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
        prompt = f"Generate YouTube metadata for this story. Return JSON only with keys: video_title, description, hashtags.\n\n{raw_text[:2000]}"
        response = client.models.generate_content(model='gemini-4-hydrogen', contents=prompt)
        metadata = json.loads(response.text.strip().replace("```json", "").replace("```", ""))
    except Exception:
        metadata = {}

    raw_tags = metadata.get("hashtags", "#Story")
    if isinstance(raw_tags, list): raw_tags = " ".join(raw_tags)

    return {
        "short_form_highlight": " ".join([s["content"] for s in slides]),
        "video_title": metadata.get("video_title", lesson_title),
        "description": metadata.get("description", "Enjoy!"),
        "hashtags": str(raw_tags)
    }

def create_video(video_paths, audio_paths, output_path, video_type, slide_texts):
    print(f"🎬 Creating fast-paced {video_type} video with Word-by-Word text...")
    clips = []
    width, height = 1080, 1920 # Force vertical for Shorts

    for i, (vid_path, audio_path) in enumerate(zip(video_paths, audio_paths)):
        audio_clip = AudioFileClip(str(audio_path))
        duration = audio_clip.duration + 0.2 # slight padding
        
        # 1. Background
        if vid_path and os.path.exists(vid_path):
            bg_clip = VideoFileClip(str(vid_path)).without_audio()
            bg_clip = bg_clip.resize(height=height).crop(x_center=bg_clip.w/2, width=width)
            if bg_clip.duration < duration: bg_clip = bg_clip.fx(vfx.loop, duration=duration)
            else: bg_clip = bg_clip.subclip(0, duration)
        else:
            bg_clip = ColorClip(size=(width, height), color=(15, 15, 15), duration=duration)

        # 2. Word-by-Word Text (Chunks of 3 words)
        caption_text = slide_texts[i] if i < len(slide_texts) else ""
        
        if caption_text:
            words = caption_text.split()
            # Group words into chunks of 3
            chunks = [" ".join(words[j:j+3]) for j in range(0, len(words), 3)]
            
            if not chunks:
                chunks = [""]
                
            # Calculate how long each chunk stays on screen
            time_per_chunk = duration / len(chunks)
            
            text_clips = []
            for j, chunk in enumerate(chunks):
                if chunk.strip():
                    txt_clip = TextClip(
                        chunk, 
                        fontsize=75, # Bigger font since it's only 3 words
                        color='white', 
                        font=str(FONT_FILE),
                        stroke_color='black', 
                        stroke_width=3, 
                        size=(width * 0.85, None),
                        method='caption', 
                        align='center',
                        bg_color='rgba(0,0,0,0.7)' # Keeps the dark background box
                    )
                    # Set the exact time this chunk appears and disappears
                    txt_clip = txt_clip.set_start(j * time_per_chunk).set_duration(time_per_chunk)
                    txt_clip = txt_clip.set_position(('center', 0.65), relative=True)
                    text_clips.append(txt_clip)
            
            # Combine the background with all the text chunks for this scene
            final_clip = CompositeVideoClip([bg_clip] + text_clips)
        else:
            final_clip = bg_clip

        final_clip = final_clip.set_audio(audio_clip)
        clips.append(final_clip)

        if vid_path and os.path.exists(vid_path): os.remove(vid_path)

    final_video = concatenate_videoclips(clips, method="compose")
    final_video.write_videofile(str(output_path), fps=30, codec="libx264", audio_codec="aac", preset="fast", threads=4)
    print(f"✅ {video_type.capitalize()} video created successfully!")
