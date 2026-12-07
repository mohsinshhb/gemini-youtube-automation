# FILE: src/generator.py
# FINAL VERSION: Auto-Metadata, Captions, and Static Images.

import os
import json
import time
import random
import requests
import asyncio
import edge_tts
from io import BytesIO
from google import genai
from moviepy.editor import AudioFileClip, ImageClip, CompositeAudioClip, concatenate_videoclips, vfx, CompositeVideoClip, TextClip
from moviepy.config import change_settings
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from pathlib import Path
from pydub import AudioSegment

# --- Configuration ---
ASSETS_PATH = Path("assets")
FONT_FILE = ASSETS_PATH / "fonts/arial.ttf"
BACKGROUND_MUSIC_PATH = ASSETS_PATH / "music/bg_music.mp3"
FALLBACK_THUMBNAIL_FONT = ImageFont.load_default()

if os.name == 'posix':
    change_settings({"IMAGEMAGICK_BINARY": "/usr/bin/convert"})

def get_pexels_image(query, video_type):
    """Searches for a relevant image on Pixabay and returns the image object."""
    pixabay_api_key = os.getenv("PIXABAY_API_KEY")
    if not pixabay_api_key: return None

    orientation = 'horizontal' if video_type == 'long' else 'vertical'
    search_terms = [query, " ".join(query.split()[:2]), "story", "abstract"]

    for term in search_terms:
        if not term.strip(): continue
        try:
            params = {
                "key": pixabay_api_key, "q": term, "image_type": "photo",
                "orientation": orientation, "per_page": 1, "safesearch": "true"
            }
            response = requests.get("https://pixabay.com/api/", params=params, timeout=10)
            data = response.json()
            
            if data.get('hits') and len(data['hits']) > 0:
                image_url = data['hits'][0]['largeImageURL']
                image_response = requests.get(image_url, timeout=10)
                return Image.open(BytesIO(image_response.content)).convert("RGBA")
        except Exception:
            pass
    return None

def text_to_speech(text, output_path):
    """Converts text to speech using Edge-TTS, with a local offline Piper fallback."""
    print(f"🎤 Converting script to a natural male voice...")
    temp_mp3_path = str(output_path).replace('.mp3', '_temp.mp3')
    wav_path = str(output_path.with_suffix('.wav'))
    
    primary_voice = "en-US-AndrewNeural" 
    fallback_voice = "en-US-GuyNeural" 

    async def _generate_edge_audio(voice_name):
        communicate = edge_tts.Communicate(text, voice_name)
        await communicate.save(temp_mp3_path)

    # --- TRY EDGE-TTS FIRST ---
    for attempt in range(5):
        try:
            asyncio.run(_generate_edge_audio(primary_voice))
            if not os.path.exists(temp_mp3_path) or os.path.getsize(temp_mp3_path) < 1000:
                raise ValueError("Edge-TTS returned an empty file.")
            break
        except Exception as e:
            print(f"⚠️ Edge-TTS Attempt {attempt + 1} failed: {e}")
            if attempt == 4:
                print("🔄 Switching to offline Piper TTS fallback...")
                try:
                    import subprocess
                    # Download a free voice model for Piper (if not already downloaded)
                    model_path = "en_US-lessac-medium.onnx"
                    if not os.path.exists(model_path):
                        print("📥 Downloading Piper voice model...")
                        subprocess.run(["wget", "-q", "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx"], check=True)
                        subprocess.run(["wget", "-q", "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json"], check=True)
                    
                    print("🎙️ Generating audio with Piper...")
                    # Generate audio using Piper
                    subprocess.run(["piper", "--model", model_path, "--output_file", temp_mp3_path], input=text.encode('utf-8'), check=True)
                    
                    if not os.path.exists(temp_mp3_path) or os.path.getsize(temp_mp3_path) < 1000:
                        raise ValueError("Piper also returned an empty file.")
                    break
                except Exception as e2:
                    print(f"❌ Piper fallback also failed: {e2}")
                    raise e2
            time.sleep((2 ** attempt) + random.uniform(0, 1))

    # --- CONVERT TO WAV ---
    try:
        audio = AudioSegment.from_mp3(temp_mp3_path)
        audio.export(wav_path, format="wav", codec="pcm_s16le")
        os.remove(temp_mp3_path)
        print(f"✅ Speech generated successfully!")
        return Path(wav_path)
    except Exception as e:
        print(f"❌ ERROR: Failed to process audio file: {e}")
        if os.path.exists(temp_mp3_path): 
            os.remove(temp_mp3_path)
        raise

def generate_lesson_content(lesson_title):
    """Reads custom script, splits into slides, and uses Gemini to generate YouTube Metadata."""
    print(f"📖 Reading script and generating YouTube metadata...")
    try:
        script_file = Path("my_script.txt")
        with open(script_file, "r", encoding="utf-8") as f:
            raw_text = f.read().strip()

        # 1. Split script into slides for the video
        blocks = [b.strip() for b in raw_text.split("\n\n") if b.strip()]
        slides = []
        for block in blocks:
            lines = block.split("\n")
            title = lines[0].strip()
            content = " ".join([l.strip() for l in lines[1:]]) if len(lines) > 1 else " " 
            slides.append({"title": title, "content": content})

        # 2. Use Gemini to generate Title, Description, and Hashtags based on the script
        client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
        prompt = f"""
        Read the following story script and generate YouTube metadata for it.
        Return ONLY a valid JSON object with these exact keys:
        "video_title": A catchy, clickable YouTube title (under 70 characters).
        "description": A 2-3 sentence engaging description for the video.
        "hashtags": A single string of 5 relevant hashtags (e.g., "#Story #Funny #KidsStories").
        
        SCRIPT:
        {raw_text[:2000]}
        """
        
        try:
            response = client.models.generate_content(model='gemini-4-hydrogen', contents=prompt)
            json_str = response.text.strip().replace("```json", "").replace("```", "")
            metadata = json.loads(json_str)
            ai_title = metadata.get("video_title", lesson_title)
            ai_desc = metadata.get("description", "Enjoy this story!")
            ai_tags = metadata.get("hashtags", "#Story #Funny")
        except Exception as e:
            print(f"⚠️ Gemini metadata generation failed, using defaults: {e}")
            ai_title = lesson_title
            ai_desc = "Enjoy today's story!"
            ai_tags = "#Story #Funny #Viral"

        short_highlight = slides[0]["content"][:200] + "..." if slides else "Check out the full video!"

        return {
            "long_form_slides": slides,
            "short_form_highlight": short_highlight,
            "video_title": ai_title,
            "description": ai_desc,
            "hashtags": ai_tags
        }
    except Exception as e:
        raise

def generate_visuals(output_dir, video_type, slide_content=None, thumbnail_title=None, slide_number=0, total_slides=0):
    output_dir.mkdir(exist_ok=True, parents=True)
    is_thumbnail = thumbnail_title is not None

    width, height = (1920, 1080) if video_type == 'long' else (1080, 1920)
    title = thumbnail_title if is_thumbnail else slide_content.get("title", "")
    bg_image = get_pexels_image(title, video_type)

    if not bg_image:
        bg_image = Image.new('RGBA', (width, height), color=(12, 17, 29))
    bg_image = bg_image.resize((width, height)).filter(ImageFilter.GaussianBlur(5))
    darken_layer = Image.new('RGBA', bg_image.size, (0, 0, 0, 150))
    final_bg = Image.alpha_composite(bg_image, darken_layer).convert("RGB")

    draw = ImageDraw.Draw(final_bg)

    try:
        title_font = ImageFont.truetype(str(FONT_FILE), 80 if video_type == 'long' else 90)
        content_font = ImageFont.truetype(str(FONT_FILE), 45 if video_type == 'long' else 55)
    except IOError:
        title_font = content_font = FALLBACK_THUMBNAIL_FONT

    if not is_thumbnail:
        header_height = int(height * 0.18)
        draw.rectangle([0, 0, width, header_height], fill=(25, 40, 65, 200))
        bbox = draw.textbbox((0, 0), title, font=title_font)
        draw.text(((width - (bbox[2] - bbox[0])) / 2, (header_height - (bbox[3] - bbox[1])) / 2), title, font=title_font, fill=(255, 255, 255))

        content = slide_content.get("content", "")
        is_special_slide = len(content.split()) < 10
        words = content.split()
        lines = []
        current_line = ""
        for word in words:
            test_line = f"{current_line} {word}".strip()
            if draw.textbbox((0, 0), test_line, font=content_font)[2] < width * 0.85:
                current_line = test_line
            else:
                lines.append(current_line)
                current_line = word
        lines.append(current_line)

        line_height = content_font.getbbox("A")[3] + 15
        y_text = (height - (len(lines) * line_height)) / 2 if is_special_slide else header_height + 100
        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=content_font)
            draw.text(((width - (bbox[2] - bbox[0])) / 2, y_text), line, font=content_font, fill=(230, 230, 230))
            y_text += line_height
    else:
        bbox = draw.textbbox((0, 0), title, font=title_font)
        draw.text(((width - (bbox[2] - bbox[0])) / 2, (height - (bbox[3] - bbox[1])) / 2), title, font=title_font, fill=(255, 255, 255), stroke_width=2, stroke_fill="black")

    file_prefix = "thumbnail" if is_thumbnail else f"slide_{slide_number:02d}"
    path = output_dir / f"{file_prefix}.png"
    final_bg.save(path)
    return str(path)

def create_video(slide_paths, audio_paths, output_path, video_type, slide_texts):
    print(f"🎬 Creating {video_type} video with auto-captions...")
    try:
        image_clips = []
        for i, (img_path, audio_path) in enumerate(zip(slide_paths, audio_paths)):
            audio_clip = AudioFileClip(str(audio_path))
            duration = audio_clip.duration + 0.5
            
            # Base image with static (no zoom) and fade transitions
            img_clip = ImageClip(img_path).set_duration(duration).set_audio(audio_clip).fadein(0.5).fadeout(0.5)
            
            # Add automatic caption overlay
            caption_text = slide_texts[i] if i < len(slide_texts) else ""
            if caption_text:
                try:
                    # Create the caption text box
                    txt_clip = TextClip(
                        caption_text,
                        fontsize=50 if video_type == 'long' else 65,
                        color='white',
                        font=str(FONT_FILE),
                        stroke_color='black',
                        stroke_width=3,
                        size=(int(1920 * 0.85) if video_type == 'long' else int(1080 * 0.85), None),
                        method='caption',
                        align='center'
                    )
                    # Position it at the bottom
                    txt_clip = txt_clip.set_position(('center', 0.8), relative=True).set_duration(duration)
                    img_clip = CompositeVideoClip([img_clip, txt_clip], size=img_clip.size)
                except Exception as e:
                    print(f"⚠️ Caption error on slide {i+1}: {e}")
            
            image_clips.append(img_clip)

        final_video = concatenate_videoclips(image_clips, method="compose")

        if BACKGROUND_MUSIC_PATH.exists():
            bg_music = AudioFileClip(str(BACKGROUND_MUSIC_PATH)).volumex(0.05)
            if bg_music.duration < final_video.duration:
                bg_music = bg_music.fx(vfx.loop, duration=final_video.duration)
            else:
                bg_music = bg_music.subclip(0, final_video.duration)

            final_video = final_video.set_audio(CompositeAudioClip([final_video.audio.volumex(1.2), bg_music]))

        final_video.write_videofile(str(output_path), fps=24, codec="libx264", audio_codec="aac", audio_bitrate="192k", preset="medium", threads=4)
        print(f"✅ {video_type.capitalize()} video created successfully!")
    except Exception as e:
        raise
