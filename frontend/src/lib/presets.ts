import { Camera, Clapperboard, Film, Image as ImageIcon, KeyRound, Layers, Music, PersonStanding, Scissors } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

export interface SizePreset {
  id: string
  label: string
  note: string
  width: number
  height: number
}

/** Native generation sizes. The studio does not crop or resize results afterwards. */
export const IMAGE_PRESETS: SizePreset[] = [
  { id: 'x-landscape', label: 'X landscape', note: '16:9', width: 1536, height: 864 },
  { id: 'square', label: 'Square', note: '1:1', width: 1024, height: 1024 },
  { id: 'portrait', label: 'Instagram portrait', note: '4:5', width: 1024, height: 1280 },
  { id: 'vertical', label: 'Vertical', note: '9:16', width: 864, height: 1536 },
  { id: 'thumbnail', label: 'YouTube thumbnail', note: '16:9', width: 1280, height: 720 },
]

export const VIDEO_PRESETS: SizePreset[] = [
  { id: 'x-landscape', label: 'X landscape', note: '16:9', width: 832, height: 480 },
  { id: 'vertical', label: 'Vertical video', note: '9:16', width: 480, height: 832 },
  { id: 'portrait', label: 'Instagram portrait', note: '4:5', width: 640, height: 800 },
  { id: 'square', label: 'Square', note: '1:1', width: 640, height: 640 },
  { id: 'hd', label: '720p landscape', note: '16:9, heavier', width: 1280, height: 720 },
]

export type VideoMode = 't2v' | 'i2v' | 'flf2v' | 'keyframes' | 'r2v' | 'v2v' | 'animate' | 'a2v'

export interface ModeInfo {
  id: VideoMode
  label: string
  icon: LucideIcon
  hint: string
}

export const VIDEO_MODES: ModeInfo[] = [
  { id: 't2v', label: 'Text to video', icon: Clapperboard, hint: 'Describe a scene and Crynux generates the clip.' },
  { id: 'i2v', label: 'Image to video', icon: ImageIcon, hint: 'Animate a still image. The image becomes the first frame.' },
  { id: 'flf2v', label: 'First and last frame', icon: Film, hint: 'Provide the opening and closing frames and let the model fill the motion.' },
  { id: 'keyframes', label: 'Keyframes', icon: KeyRound, hint: 'Pin images at chosen frame numbers. Use -1 for the last frame.' },
  { id: 'r2v', label: 'References', icon: Layers, hint: 'Guide the video with character or style references (images, video or audio).' },
  { id: 'v2v', label: 'Edit video', icon: Scissors, hint: 'Restyle or edit an existing video, optionally with a mask.' },
  { id: 'animate', label: 'Character animation', icon: PersonStanding, hint: 'Animate a character from pose and face videos, or replace a character in a scene.' },
  { id: 'a2v', label: 'Audio driven', icon: Music, hint: 'Drive an image with an audio track (for example lip sync).' },
]

export const CAMERA_CHIPS = [
  'slow push in', 'pull back', 'tracking shot', 'orbiting camera', 'handheld', 'crane up',
  'static tripod shot', 'whip pan', 'slow motion', 'time lapse', 'shallow depth of field', 'aerial drone shot',
]

export const CameraIcon = Camera
