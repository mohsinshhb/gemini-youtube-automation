# FILE: src/generator.py
# UPGRADE: Moving Video Backgrounds + Captions + Hashtag Fix

import os
import json
import time
import random
import requests
import asyncio
import edge_tts
from io import BytesIO
from google import genai
from moviepy.editor import VideoFileClip, AudioFileClip, CompositeAudioClip, concatenate_videoclips, vfx, CompositeVideoClip, TextClip
from moviepy.config import change_settings
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
from pydub import AudioSegment
from gtts import gTTS

# --- Configuration ---
ASSETS_PATH = Path("assets")
FONT_FILE = ASSETS_PATH / "fonts/arial.ttf"

if os.name == 'posix':
    change_settings({"IMAGEMAGICK_BINARY": "/usr/bin/convert"})

def get_pixabay_video(query, video_type):
    """Searches for a relevant MOVING VIDEO on Pixabay and downloads it."""
    pixabay_api_key = os.getenv("PIXABAY_API_KEY")
    if not pixabay_api_key: return None

    orientation = 'horizontal' if video_type == 'long' else 'vertical'
    
    # Clean up the search query (use first 3 words for better results)
    search_term = " ".join(query.split()[:3])
    
    try:
        params = {
            "key": pixabay_api_key, "q": search_term, "video_type": "film",
            "orientation": orientation, "per_page": 3, "safesearch": "true"
        }
        response = requests.get("https://pixabay.com/api/videos/", params=params, timeout=10)
        data = response.json()
        
        if data.get('hits') and len(data['hits']) > 0:
            # Get the medium quality video URL
            video_url = data['hits'][0]['videos']['medium']['url']
            
            # Download the video to a temporary file
            video_path = f"output/temp_video_{random.randint(1000,9999)}.mp4"
            with requests.get(video_url, stream=True, timeout=15) as r:
                r.raise_for_status()
                with open(video_path, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        f.write(chunk)
            return video_path
    except Exception as e:
        print(f"❌ Video download error: {e}")
    return None

def text_to_speech(text, output_path):
    """Tries Edge-TTS first, falls back to gTTS."""
    print(f"🎤 Converting script to audio...")
    if not text or not text.strip() or len(text.strip()) < 2:
        text = "Next." 
        
    temp_mp3_path = str(output_path).replace('.mp3', '_temp.mp3')
    wav_path = str(output_path.with_suffix('.wav'))
    
    success = False
    async def _generate_edge_audio(voice_name):
        communicate = edge_tts.Communicate(text, voice_name)
        await communicate.save(temp_mp3_path)

    for attempt in range(3):
        try:
            asyncio.run(_generate_edge_audio("en-US-AndrewNeural"))
            if os.path.exists(temp_mp3_path) and os.path.getsize(temp_mp3_path) > 1000:
                success = True
                break
        except Exception:
            time.sleep(2)

    if not success:
        print("🔄 Falling back to Google TTS...")
        tts = gTTS(text=text, lang='en', slow=False)
        tts.save(temp_mp3_path)

    audio = AudioSegment.from_mp3(temp_mp3_path)
    audio.export(wav_path, format="wav", codec="pcm_s16le")
    os.remove(temp_mp3_path)
    return Path(wav_path)

def generate_lesson_content(lesson_title):
    """Reads script and generates YouTube metadata."""
    script_file = Path("my_script.txt")
    with open(script_file, "r", encoding="utf-8") as f:
        raw_text = f.read().strip()

    blocks = [b.strip() for b in raw_text.split("\n\n") if b.strip()]
    slides = []
    for block in blocks:
        lines = block.split("\n")
        title = lines[0].strip()
        content = " ".join([l.strip() for l in lines[1:]]) if len(lines) > 1 else " " 
        slides.append({"title": title, "content": content})

    try:
        client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
        prompt = f"Generate YouTube metadata for this story. Return JSON only with keys: video_title, description, hashtags.\n\n{raw_text[:2000]}"
        response = client.models.generate_content(model='gemini-4-hydrogen', contents=prompt)
        metadata = json.loads(response.text.strip().replace("```json", "").replace("```", ""))
    except Exception as e:
        print(f"⚠️ Gemini metadata failed: {e}")
        metadata = {}

    # 👈 FIX: Ensure hashtags are ALWAYS a string, even if Gemini returns a list
    raw_tags = metadata.get("hashtags", "#Story")
    if isinstance(raw_tags, list):
        raw_tags = " ".join(raw_tags)
    else:
        raw_tags = str(raw_tags)

    return {
        "long_form_slides": slides,
        "short_form_highlight": slides[0]["content"][:200] + "...",
        "video_title": metadata.get("video_title", lesson_title),
        "description": metadata.get("description", "Enjoy!"),
        "hashtags": raw_tags
    }

def generate_visuals(*args, **kwargs):
    """Not used for videos anymore, but kept to prevent import errors."""
    pass

def create_video(video_paths, audio_paths, output_path, video_type, slide_texts):
    print(f"🎬 Creating {video_type} video with MOVING backgrounds...")
    try:
        clips = []
        width, height = (1920, 1080) if video_type == 'long' else (1080, 1920)

        for i, (vid_path, audio_path) in enumerate(zip(video_paths, audio_paths)):
            audio_clip = AudioFileClip(str(audio_path))
            duration = audio_clip.duration + 0.5
            
            # 1. Load the video background
            if vid_path and os.path.exists(vid_path):
                bg_clip = VideoFileClip(str(vid_path)).without_audio()
                # Resize and crop to fit vertical/horizontal frame
                bg_clip = bg_clip.resize(height=height).crop(x_center=bg_clip.w/2, width=width)
                # Loop or trim the video to match the audio length
                if bg_clip.duration < duration:
                    bg_clip = bg_clip.fx(vfx.loop, duration=duration)
                else:
                    bg_clip = bg_clip.subclip(0, duration)
            else:
                # Fallback to black screen if video fails
                from moviepy.editor import ColorClip
                bg_clip = ColorClip(size=(width, height), color=(0,0,0), duration=duration)

            # 2. Add Captions
            caption_text = slide_texts[i] if i < len(slide_texts) else ""
            if caption_text:
                txt_clip = TextClip(
                    caption_text,
                    fontsize=60 if video_type == 'long' else 70,
                    color='white',
                    font=str(FONT_FILE),
                    stroke_color='black',
                    stroke_width=4,
                    size=(width * 0.85, None),
                    method='caption',
                    align='center'
                ).set_position(('center', 0.75), relative=True).set_duration(duration)
                
                final_clip = CompositeVideoClip([bg_clip, txt_clip])
            else:
                final_clip = bg_clip

            final_clip = final_clip.set_audio(audio_clip)
            clips.append(final_clip)

            # Clean up temp video
            if vid_path and os.path.exists(vid_path):
                os.remove(vid_path)

        final_video = concatenate_videoclips(clips, method="compose")
        final_video.write_videofile(str(output_path), fps=30, codec="libx264", audio_codec="aac", preset="fast", threads=4)
        print(f"✅ {video_type.capitalize()} video created successfully!")
    except Exception as e:
        print(f"❌ Video creation error: {e}")
        raise
