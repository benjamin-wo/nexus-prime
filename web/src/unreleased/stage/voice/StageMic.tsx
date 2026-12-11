import type { MicSlotProps } from "../StagePage";
import { MicButton } from "./MicButton";
import { useVoice } from "./useVoice";

/** The Stage's microphone: the voice hook wired to this page's socket. Hidden when the browser
 * has no microphone or permission was refused; the keyboard stays available either way. */
export function StageMic({ voiceState, send, sendBinary, subscribeAudio }: MicSlotProps) {
  const voice = useVoice({ send, sendBinary, subscribeAudio, voiceState });
  if (!voice.supported) return null;
  return <MicButton {...voice} voiceState={voiceState} />;
}
