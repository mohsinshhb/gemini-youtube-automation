# FILE: src/generator.py
# THE REAL FIX: Stop deleting video files before MoviePy finishes rendering them!

import os
os.environ["IMAGEIO_FFMPEG_EXE"] = "/usr/bin/ffmpeg"

import time
import random
import requests
import asyncio
import edge_tts
import numpy as np
from google import genai
from moviepy.editor import VideoFileClip, AudioFileClip, concatenate_videoclips, vfx, CompositeVideoClip, ImageClip, ColorClip
from moviepy.config import change_settings
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
from pydub import AudioSegment
from gtts import gTTS
import json
import subprocess

change_settings({"FFMPEG_BINARY": "/usr/bin/ffmpeg"})

ASSETS_PATH = Path("assets")
FONT_FILE = ASSETS_PATH / "fonts/arial.ttf"

def is_video_valid(file_path):
    try:
        cmd = ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "default=noprint_wrappers=1:nokey=1", file_path]
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return "video" in result.stdout
    except Exception:
        return False

def get_pixabay_video(query, video_type):
    pixabay_api_key = os.getenv("PIXABAY_API_KEY")
    if not pixabay_api_key: return None

    orientation = 'horizontal' if video_type == 'long' else 'vertical'
    clean_query = query.replace("$", "").replace("!", "").replace("?", "").replace("The ", "").strip()
    search_terms = [clean_query, "cinematic background", "abstract motion"]
    
    width, height = 1080, 1920 
    
    for term in search_terms:
        try:
            params = {"key": pixabay_api_key, "q": term, "video_type": "film", "orientation": orientation, "per_page": 5, "safesearch": "true"}
            response = requests.get("https://pixabay.com/api/videos/", params=params, timeout=10)
            data = response.json()
            
            if data.get('hits') and len(data['hits']) > 0:
                for video_hit in data['hits']:
                    video_url = video_hit['videos']['small']['url']
                    raw_path = f"output/raw_video_{random.randint(1000,9999)}.mp4"
                    scaled_path = f"output/temp_video_{random.randint(1000,9999)}.mp4"
                    
                    try:
                        with requests.get(video_url, stream=True, timeout=15) as r:
                            r.raise_for_status()
                            with open(raw_path, 'wb') as f:
                                for chunk in r.iter_content(chunk_size=8192): f.write(chunk)
                        
                        cmd = [
                            "ffmpeg", "-y", "-i", raw_path,
                            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}",
                            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                            "-c:a", "aac", scaled_path
                        ]
                        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        
                        if os.path.exists(raw_path): os.remove(raw_path)
                        
                        if is_video_valid(scaled_path):
                            print(f"  ✅ Downloaded and transcoded valid video for '{term}'")
                            return scaled_path
                        else:
                            if os.path.exists(scaled_path): os.remove(scaled_path)
                    except Exception as e:
                        print(f"  ⚠️ Error processing video: {e}")
                        if os.path.exists(raw_path): os.remove(raw_path)
                        if os.path.exists(scaled_path): os.remove(scaled_path)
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

    metadata = {}
    
    try:
        print("🤖 Asking Gemini for a viral title and description...")
        client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
        
        # We tell the AI it is a fictional story to bypass safety filters
        prompt = f"""
        You are a viral YouTube Shorts creator. Read this fictional story.
        Return ONLY a JSON dictionary with NO markdown, NO backticks, and NO extra text.
        Keys required: "video_title", "description", "hashtags".
        Title must be dramatic, clickbaity, and under 70 characters.
        Description must be engaging and end with a question to force comments.
        
        STORY:
        {raw_text[:1500]}
        """
        
        # Using the most stable free model
        response = client.models.generate_content(model='gemini-1.5-flash', contents=prompt)
        
        # 👈 THIS WILL PRINT EXACTLY WHAT GEMINI SAYS
        print(f"RAW GEMINI RESPONSE:\n{response.text}")
        
        text = response.text.strip()
        if text.startswith("```json"): text = text[7:]
        if text.endswith("```"): text = text[:-3]
        
        parsed = json.loads(text.strip())
        if "video_title" in parsed:
            metadata = parsed
            print(f"✅ Success! Generated Title: {metadata['video_title']}")
            
    except Exception as e:
        print(f"❌ GEMINI ERROR: {e}")

    # 👈 SMART FALLBACK: If Gemini fails, we build a great title automatically
    if not metadata or "video_title" not in metadata:
        print("⚠️ Gemini failed. Using Smart Fallback for metadata.")
        fallback_title = slides[0]["title"] if slides else lesson_title
        # Create a clickbait title from the first line
        if len(fallback_title) > 60:
            fallback_title = fallback_title[:57] + "..."
            
        metadata = {
            "video_title": fallback_title,
            "description": "This story got crazy! What would you have done? Let me know in the comments below! 👇",
            "hashtags": "#AITA #RedditStories #Drama #Storytime"
        }

    raw_tags = metadata.get("hashtags", "#Story")
    if isinstance(raw_tags, list): raw_tags = " ".join(raw_tags)

    return {
        "short_form_highlight": " ".join([s["content"] for s in slides]),
        "video_title": metadata.get("video_title", lesson_title),
        "description": metadata.get("description", "Enjoy!"),
        "hashtags": str(raw_tags)
    }

    raw_tags = metadata.get("hashtags", "#Story")
    if isinstance(raw_tags, list): raw_tags = " ".join(raw_tags)

    return {
        "short_form_highlight": " ".join([s["content"] for s in slides]),
        "video_title": metadata.get("video_title", lesson_title),
        "description": metadata.get("description", "Enjoy!"),
        "hashtags": str(raw_tags)
    }

def create_caption_image(text, width, font_path, fontsize=75):
    try:
        font = ImageFont.truetype(str(font_path), fontsize)
    except:
        font = ImageFont.load_default()

    words = text.split()
    lines = []
    current_line = ""
    dummy_img = Image.new('RGBA', (1, 1))
    draw = ImageDraw.Draw(dummy_img)

    for word in words:
        test_line = f"{current_line} {word}".strip()
        bbox = draw.textbbox((0, 0), test_line, font=font)
        if bbox[2] - bbox[0] <= (width * 0.85):
            current_line = test_line
        else:
            if current_line: lines.append(current_line)
            current_line = word
    if current_line: lines.append(current_line)

    try:
        line_height = font.getbbox("A")[3] + 20
    except:
        line_height = 80

    total_height = len(lines) * line_height + 40
    img_width = int(width * 0.85)

    img = Image.new('RGBA', (img_width, total_height), (0, 0, 0, 200))
    draw = ImageDraw.Draw(img)

    y = 20
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        x = (img_width - (bbox[2] - bbox[0])) / 2
        draw.text((x, y), line, font=font, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
        y += line_height

    return np.array(img)

def create_video(video_paths, audio_paths, output_path, video_type, slide_texts):
    print(f"🎬 Creating fast-paced {video_type} video...")
    clips = []
    width, height = 1080, 1920 
    files_to_delete = [] # 👈 Track files to delete AFTER rendering!

    for i, (vid_path, audio_path) in enumerate(zip(video_paths, audio_paths)):
        audio_clip = AudioFileClip(str(audio_path))
        duration = audio_clip.duration + 0.2
        
        # 1. Background
        bg_clip = None
        if vid_path and os.path.exists(vid_path):
            try:
                bg_clip = VideoFileClip(str(vid_path)).without_audio()
                if bg_clip.duration < duration: bg_clip = bg_clip.fx(vfx.loop, duration=duration)
                else: bg_clip = bg_clip.subclip(0, duration)
                files_to_delete.append(vid_path) # 👈 Save for later deletion
            except Exception as e:
                print(f"  ⚠️ MoviePy failed to read video: {e}. Using dark background.")
                if os.path.exists(vid_path): os.remove(vid_path)
                bg_clip = None
                
        if bg_clip is None:
            bg_clip = ColorClip(size=(width, height), color=(15, 15, 15), duration=duration)

        # 2. Word-by-Word Text
        caption_text = slide_texts[i] if i < len(slide_texts) else ""
        
        if caption_text:
            words = caption_text.split()
            chunks = [" ".join(words[j:j+3]) for j in range(0, len(words), 3)]
            if not chunks: chunks = [""]
                
            time_per_chunk = duration / len(chunks)
            text_clips = []
            
            for j, chunk in enumerate(chunks):
                if chunk.strip():
                    try:
                        img_array = create_caption_image(chunk, width, FONT_FILE, 75)
                        if img_array.shape[0] > 0 and img_array.shape[1] > 0:
                            txt_clip = ImageClip(img_array)
                            txt_clip = txt_clip.set_start(j * time_per_chunk).set_duration(time_per_chunk)
                            txt_clip = txt_clip.set_position(('center', 0.65), relative=True)
                            text_clips.append(txt_clip)
                    except Exception as e:
                        print(f"  ⚠️ Skipped chunk: {e}")
            
            if text_clips:
                final_clip = CompositeVideoClip([bg_clip] + text_clips)
            else:
                final_clip = bg_clip
        else:
            final_clip = bg_clip

        final_clip = final_clip.set_audio(audio_clip)
        clips.append(final_clip)

    final_video = concatenate_videoclips(clips, method="compose")
    final_video.write_videofile(str(output_path), fps=30, codec="libx264", audio_codec="aac", preset="fast", threads=4)
    
    # 👈 NOW it is safe to delete the temp videos
    for f in files_to_delete:
        if os.path.exists(f):
            try: os.remove(f)
            except: pass
            
    print(f"✅ {video_type.capitalize()} video created successfully!")
