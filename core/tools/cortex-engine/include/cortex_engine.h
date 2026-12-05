/* cortex-engine: LFM3-Omni with the NPU vision encoder and the LM in one runtime.
 *
 * The latest camera frame is encoded (NPU + CPU islands) and read into the LM's memory in the background, so an ask
 * only reads the question. Every call returns immediately; results arrive as JSON lines through the event callback
 * given to ce_open, from engine threads:
 *   {"type":"token","text":...}
 *   {"type":"done","ttft_ms":..,"total_ms":..,"n_out":..,"view_frame_id":..,"view_age_ms":..,"cancelled":..,"stop":..}
 *   {"type":"view","frame_id":..,"skipped":..,"cos":..,"prep_ms":..,"encode_ms":..[,"read_ms":..,"preempted":..]}
 *   {"type":"error","what":...}
 * Hands-free listening (ce_set_listening on): the VAD finds each utterance in the pushed audio, its speech is encoded
 * and read into the LM while the user talks, and the answer starts when they stop:
 *   {"type":"speech_start","at_ms":..}            at_ms: position in the pushed audio since listening went on
 *   {"type":"speech_end","at_ms":..,"speech_ms":..}
 *   then token events with "voice":true and a done event with "voice":true, "end_to_first_ms" (speech end called ->
 *   first token), "wait_ms" (speech end -> generation starts) and "speech_ms".
 * Speech start refreshes the view from the latest frame (ce_refresh is ignored while the user talks) and cancels an
 * answer still running (barge-in). Audio between utterances is never given to the model.
 * Speech out (speak, on by default): every answer is also spoken in the model's own voice on the speaker as it is
 * made. The mic is muted from the answer's start until mute_tail_ms after its sound ends (so no barge-in by voice:
 * ce_cancel is the cut), and a new answer cuts the last one's sound:
 *   {"type":"sound_start","at_ms":..[,"voice":true,"end_to_sound_ms":..]}   at_ms: steady clock
 *   {"type":"sound_end","at_ms":..,"sound_ms":..,"gaps":..,"cut":..[,"voice":true]}   one per answer, also with no audio
 *   done gains "frames", "frame_ms", "codec_ms", "sound_ms" (and "end_to_sound_ms" for a spoken question when the
 *   sound began before done). A speaker that will not open is an error event "speaker: ..." and answers are text.
 *   ce_status gains "speak", "talking", "muted", "prebuffer_ms".
 *
 * Tool calls (config "tools": the tools as one JSON object per line, the model's own schema form): every answer opens
 * with "<think></think>" as in the model's template, and when its first token is <tool_call> the answer is the call:
 * made as text only, never spoken or sent as token events, then
 *   {"type":"tool_call","text":"<tool_call>\n<function=NAME>\n<parameter=ARG>\nVALUE\n</parameter>\n...","gap":..}
 *   and done with "stop":"tool","tool":true. The engine then waits for ce_tool_result (status "awaiting_tool").
 *   gap: the <tool_call> logit minus the best other token's (> 0: the call won; tool_bias is added before the test).
 * Every done carries "kind": "ask" (typed or spoken question), "tool_result", "say" or "peek".
 * ce_peek is a silent question about the current view (object memory's scan): the view slot is copied into a scratch
 * slot, the question read there, the answer sampled greedily as text (never spoken, never a tool call, the mic stays
 * live) and the slot dropped, so the conversation is unchanged. Token events, then done with "kind":"peek". It is cut
 * (done "cancelled":true) by speech start, ce_cancel, or ce_ask / ce_tool_result / ce_say, which then run as usual.
 * ce_say speaks a fixed sentence in Cortex's voice (TTS on two slots of its own; the conversation is not changed).
 *
 * Config JSON: model, mmproj, split_dir, qnn_lib_dir (required); system_prompt, tools "", tool_bias 0,
 * tts_language "American English", lm_cpus [4-7], vision_cpus [1-3],
 * island_cpus [4-7], island_small_cpus [1,2] (islands while an answer holds the big cores), skip_cos 0.98, max_tokens 2048, max_history_tokens 1536 (0..n_ctx/2), n_ctx 8192 (1024..32768); audio_cpus [1-3],
 * vad_weights "/var/lib/cortex/models/silero_vad_v4.bin", vad_on 0.5, vad_off 0.35, vad_hangover_ms 500;
 * speak true, voice "female", speaker_device "plughw:0,0" ("null", "wav:<path>" for tests), ucm_card "hw:0",
 * ucm_verb "HiFi", ucm_device "Headphones", mixer {"HPHL Volume":20,"HPHR Volume":20}, prebuffer_ms 200,
 * mute_tail_ms 300, max_speech_s 180 (0..600), codec_cpus [3], codec_threads 1, speaker_cpus [3], codec_inline false.
 * cpu0 is the safety core and is refused.
 */
#ifndef CORTEX_ENGINE_H
#define CORTEX_ENGINE_H
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef void (*ce_event_cb)(const char* json_line, void* user);

void* ce_open(const char* config_json, ce_event_cb cb, void* user); /* NULL on failure, see ce_last_error */
const char* ce_last_error(void);                                    /* this thread's last ce_open error */
int ce_push_frame(void* h, const uint8_t* rgb, int w, int hgt, long frame_id); /* copies; latest frame wins */
int ce_refresh(void* h);                          /* prepare, encode, skip check, read the view */
int ce_ask(void* h, const char* text, int max_tokens); /* -1 and an error "busy" event while an ask runs */
int ce_cancel(void* h);                           /* stops the answer and cuts its sound now */
int ce_reset_history(void* h);
/* The answer to the waiting tool call (result: what the tool returned, any text). say NULL or "": the LM reads the
 * result and answers (spoken; it may call another tool). say set: the result and say are recorded as the answer and
 * say is spoken as is. Waits for sound still playing (e.g. "Checking.") instead of cutting it. -1 when no call waits
 * or the engine is busy. */
int ce_tool_result(void* h, const char* result, const char* say);
/* Speaks text in Cortex's voice (navigation cues, templates). Waits for sound still playing. -1 without a speaker or
 * while busy (an answer, or the user talking). */
int ce_say(void* h, const char* text);
/* Silent look at the current view (see above). max_tokens <= 0: 60 (capped at max_tokens). -1 with an error event
 * "busy" while an answer, another peek or the user's speech runs, "no view" before a view has been read. */
int ce_peek(void* h, const char* text, int max_tokens);
/* A short line put before every question from now on ("" clears it): mode, navigation state. */
int ce_set_state(void* h, const char* text);
/* hands-free on/off (the button). Off drops an utterance in progress. -1 if the VAD weights did not load. */
int ce_set_listening(void* h, int on);
/* microphone audio: 16 kHz mono float in [-1, 1]; copied, any length. Ignored while listening is off. */
int ce_push_audio(void* h, const float* pcm, int n);
const char* ce_status(void* h); /* JSON; valid until the next ce_status call on h */
void ce_close(void* h);

#ifdef __cplusplus
}
#endif
#endif
