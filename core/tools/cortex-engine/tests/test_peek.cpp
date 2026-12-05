// ce_peek: memory's silent look at the current view. Not spoken, not part of the conversation, never a tool call;
// cut by ce_ask, ce_cancel and speech start; refused while anything else runs or before there is a view.
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <string>
#include <thread>
#include <vector>

#include "../include/cortex_engine.h"
#include "../src/vad.h"
#include "check.h"
#include "events.h"

using namespace std::chrono;
using api_test::config;
using api_test::Events;
using api_test::json;
using api_test::show;

namespace {

const char* kLook = "Which of these can you see: keys, wallet, phone, toy? Answer with the names only.";
const char* kLong = "Describe everything you see in great detail, object by object.";

json status(void* h) { return json::parse(ce_status(h)); }

std::string tokens_text(Events& ev, size_t from, size_t to) {
    std::string t;
    auto snap = ev.snapshot();
    for (size_t i = from; i < std::min(to, snap.size()); i++)
        if (snap[i]["type"] == "token") t += snap[i].value("text", "");
    return t;
}

void play(void* h, const std::vector<float>& pcm) {  // the microphone: 20 ms pieces at real-time pace
    const size_t piece = 320;
    auto next = steady_clock::now();
    for (size_t i = 0; i < pcm.size(); i += piece) {
        CHECK(ce_push_audio(h, pcm.data() + i, (int)std::min(piece, pcm.size() - i)) == 0);
        next += milliseconds(20);
        std::this_thread::sleep_until(next);
    }
}

}  // namespace

TEST(peek_needs_a_view) {
    Events ev;
    void* h = ce_open(config().c_str(), &Events::cb, &ev);
    CHECK(h != nullptr);
    if (!h) return;
    CHECK(ce_peek(h, kLook, 30) == -1);
    CHECK(std::string(ce_last_error()) == "no view");
    size_t at = 0;
    json err;
    CHECK(ev.wait("error", &err, &at, 1000) && err["what"] == "no view");
    CHECK(ev.count("done") == 0);
    ce_close(h);
}

TEST(peek_answers_about_the_view_and_leaves_the_conversation) {
    Events ev;
    void* h = ce_open(config().c_str(), &Events::cb, &ev);
    CHECK(h != nullptr);
    if (!h) return;
    size_t at = 0;
    json view, done;
    CHECK(show(h, ev, "t001", 101, &view, &at));
    CHECK(ce_ask(h, "What is the large toy in front of me? One sentence.", 40) == 0);
    CHECK(ev.wait("done", &done, &at));
    std::this_thread::sleep_for(milliseconds(1500));  // the turn joins the history in the background
    const int hist = status(h)["history_tokens"];

    const size_t mark = ev.size();
    CHECK(ce_peek(h, kLook, 30) == 0);
    size_t p = mark;
    CHECK(ev.wait("done", &done, &p, 30000));
    const std::string text = tokens_text(ev, mark, p);
    std::printf("  peek: %s\n  done: %s\n", text.c_str(), done.dump().c_str());
    CHECK(done["kind"] == "peek");
    CHECK(done["cancelled"] == false);
    CHECK(done["view_frame_id"] == 101);
    CHECK(done["n_out"].get<int>() >= 1 && done["n_out"].get<int>() <= 30);
    CHECK(!text.empty());
    CHECK(text.find("toy") != std::string::npos || text.find("Toy") != std::string::npos);

    // nothing of the peek joins the conversation: the history is unchanged and a follow-up still runs on view 101
    std::this_thread::sleep_for(milliseconds(1500));
    CHECK(status(h)["history_tokens"].get<int>() == hist);
    CHECK(status(h)["asking"] == false);
    CHECK(ce_ask(h, "What did I ask you a moment ago? Answer in a few words.", 30) == 0);
    at = p;
    CHECK(ev.wait("done", &done, &at));
    std::printf("  follow-up: %s\n", tokens_text(ev, p, at).c_str());
    CHECK(done["kind"] == "ask" && done["view_frame_id"] == 101);
    ce_close(h);
}

TEST(peek_busy_rules) {
    Events ev;
    void* h = ce_open(config().c_str(), &Events::cb, &ev);
    CHECK(h != nullptr);
    if (!h) return;
    size_t at = 0;
    json view, done, err;
    CHECK(show(h, ev, "t001", 1, &view, &at));

    // an ask runs: the peek is refused, the ask goes on
    CHECK(ce_ask(h, kLong, 120) == 0);
    size_t e = ev.size();
    CHECK(ce_peek(h, kLook, 30) == -1);
    CHECK(ev.wait("error", &err, &e, 1000) && err["what"] == "busy");
    CHECK(ev.wait("done", &done, &at, 60000));
    CHECK(done["kind"] == "ask" && done["cancelled"] == false);

    // a peek runs: a second peek is refused
    CHECK(ce_peek(h, kLong, 120) == 0);
    e = ev.size();
    CHECK(ce_peek(h, kLook, 30) == -1);
    CHECK(ev.wait("error", &err, &e, 1000) && err["what"] == "busy");
    CHECK(ev.wait("done", &done, &at, 60000));
    CHECK(done["kind"] == "peek");
    CHECK(status(h)["asking"] == false);
    ce_close(h);
}

TEST(peek_is_cut_by_ask_and_cancel) {
    Events ev;
    void* h = ce_open(config().c_str(), &Events::cb, &ev);
    CHECK(h != nullptr);
    if (!h) return;
    size_t at = 0;
    json view, done;
    CHECK(show(h, ev, "t001", 1, &view, &at));

    // ce_ask takes over: the peek ends cancelled, then the ask is answered in full
    CHECK(ce_peek(h, kLong, 200) == 0);
    std::this_thread::sleep_for(milliseconds(300));
    auto t = steady_clock::now();
    CHECK(ce_ask(h, "What is the large toy in front of me? One sentence.", 40) == 0);
    CHECK(ev.wait("done", &done, &at, 5000));
    double ms = duration<double, std::milli>(steady_clock::now() - t).count();
    std::printf("  ask -> peek done in %.0f ms: %s\n", ms, done.dump().c_str());
    CHECK(done["kind"] == "peek" && done["cancelled"] == true && ms <= 150.0);
    CHECK(ev.wait("done", &done, &at, 60000));
    std::printf("  ask: %s\n", done.dump().c_str());
    CHECK(done["kind"] == "ask" && done["cancelled"] == false && done["n_out"].get<int>() >= 1);

    // ce_cancel
    CHECK(ce_peek(h, kLong, 200) == 0);
    std::this_thread::sleep_for(milliseconds(300));
    t = steady_clock::now();
    CHECK(ce_cancel(h) == 0);
    CHECK(ev.wait("done", &done, &at, 5000));
    ms = duration<double, std::milli>(steady_clock::now() - t).count();
    std::printf("  cancel -> peek done in %.0f ms\n", ms);
    CHECK(done["kind"] == "peek" && done["cancelled"] == true && ms <= 100.0);

    // a cancel left over from the cut peek does not cut the next ask
    CHECK(ce_ask(h, "What is this object? One sentence.", 20) == 0);
    CHECK(ev.wait("done", &done, &at, 60000));
    CHECK(done["kind"] == "ask" && done["cancelled"] == false);
    ce_close(h);
}

TEST(peek_is_silent_and_never_a_tool_call) {
    const char* tools =
        "{\"name\": \"bus_arrivals\", \"description\": \"When the next buses come at a bus stop.\", \"parameters\": "
        "{\"type\": \"object\", \"properties\": {\"service\": {\"type\": \"string\"}}, \"required\": [\"service\"]}}";
    const std::string extra = ",\"tools\":" + json(tools).dump() +
                              ",\"speak\":true,\"speaker_device\":\"wav:/tmp/ce_peek.wav\"";
    Events ev;
    void* h = ce_open(config(extra).c_str(), &Events::cb, &ev);
    if (!h) std::printf("  open failed: %s\n", ce_last_error());
    CHECK(h != nullptr);
    if (!h) return;
    size_t at = 0;
    json view, done;
    CHECK(show(h, ev, "t001", 1, &view, &at));
    const size_t mark = ev.size();
    CHECK(ce_peek(h, "When is bus 858 coming?", 30) == 0);  // asked as an ask, this is a call
    CHECK(status(h)["muted"] == false);                     // the mic stays live while memory looks
    CHECK(ev.wait("done", &done, &at, 30000));
    std::printf("  done: %s\n", done.dump().c_str());
    CHECK(done["kind"] == "peek" && !done.contains("tool") && done["stop"] != "tool");
    CHECK(done["frames"] == 0);
    std::this_thread::sleep_for(milliseconds(500));
    CHECK(ev.count("tool_call", mark) == 0);
    CHECK(ev.count("sound_start", mark) == 0 && ev.count("sound_end", mark) == 0);
    const json st = status(h);
    CHECK(st["awaiting_tool"] == false && st["talking"] == false && st["muted"] == false);
    ce_close(h);
}

TEST(peek_is_cut_by_speech_start) {
    Events ev;
    void* h = ce_open(config().c_str(), &Events::cb, &ev);
    CHECK(h != nullptr);
    if (!h) return;
    size_t at = 0;
    json view, done;
    CHECK(show(h, ev, "t001", 1, &view, &at));
    std::vector<float> q;
    int rate = 0;
    std::string err;
    CHECK(ce::read_wav_s16("/var/lib/cortex/bench/media/question1.wav", &q, &rate, &err));
    CHECK(ce_set_listening(h, 1) == 0);
    CHECK(ce_peek(h, kLong, 300) == 0);
    std::this_thread::sleep_for(milliseconds(300));
    play(h, q);
    play(h, std::vector<float>(16000, 0.0f));
    CHECK(ev.wait("done", &done, &at, 15000));
    std::printf("  peek: %s\n", done.dump().c_str());
    CHECK(done["kind"] == "peek" && done["cancelled"] == true);
    CHECK(ev.wait("done", &done, &at, 15000));
    std::printf("  spoken answer: %s\n", done.dump().c_str());
    CHECK(done["voice"] == true && done["kind"] == "ask" && done["n_out"].get<int>() >= 1);
    ce_close(h);
}
