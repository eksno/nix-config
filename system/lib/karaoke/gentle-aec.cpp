// Enable one WebRTC AEC3 experiment only in the karaoke echo-canceller process.
#include <cstdio>
#include <cstdlib>
#include "system_wrappers/include/field_trial.h"

__attribute__((constructor)) static void configure_karaoke_aec() {
    static constexpr char trials[] =
        "WebRTC-Aec3EnforceMoreTransparentNormalSuppressorTuning/Enabled/";
    webrtc::field_trial::InitFieldTrialsFromString(trials);
    if (!webrtc::field_trial::IsEnabled(
            "WebRTC-Aec3EnforceMoreTransparentNormalSuppressorTuning")) {
        std::fputs("Karaoke: could not enable gentle AEC tuning.\n", stderr);
        std::abort();
    }
    std::fputs("Karaoke AEC: gentle low-frequency suppression enabled.\n", stderr);
}
