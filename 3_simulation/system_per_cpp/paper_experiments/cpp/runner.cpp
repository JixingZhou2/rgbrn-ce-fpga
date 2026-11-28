// Standalone numerical inference only. No HDL simulator or hardware timing model.
#include "ce_core.h"
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <vector>

template <class T> void write_values(std::ofstream &stream, const T *p, size_t n) {
    stream.write(reinterpret_cast<const char *>(p), n * sizeof(T));
    if (!stream) throw std::runtime_error("Cannot write numerical output");
}

int main(int argc, char **argv) {
    try {
        if (argc != 5) throw std::runtime_error("Usage: runner input.i16 real.f64 io.i16 diagnostics.f64");
        const uint16_t endian = 1;
        if (*reinterpret_cast<const uint8_t *>(&endian) != 1)
            throw std::runtime_error("Binary protocol requires a little-endian host");
        std::ifstream input(argv[1], std::ios::binary | std::ios::ate);
        if (!input) throw std::runtime_error("Cannot open input");
        const auto bytes = input.tellg();
        if (bytes <= 0 || bytes % (256 * sizeof(int16_t)))
            throw std::runtime_error("Input must contain complete nonempty 4 x 64 int16 records");
        std::vector<int16_t> samples(static_cast<size_t>(bytes) / sizeof(int16_t));
        input.seekg(0);
        input.read(reinterpret_cast<char *>(samples.data()), bytes);
        if (!input) throw std::runtime_error("Cannot read input");
        std::ofstream real_output(argv[2], std::ios::binary), io_output(argv[3], std::ios::binary);
        std::ofstream diagnostics(argv[4], std::ios::binary);
        if (!real_output || !io_output || !diagnostics) throw std::runtime_error("Cannot open output");
        double h[128], diagnostic[4];
        iq16_t y1[64], y2[64], hi[64];
        // Warm up initialization once; timed calls below exclude serialization.
        if (ce_core_run_real(samples.data(), samples.data() + 64, samples.data() + 128,
                             samples.data() + 192, h, h + 64, diagnostic, diagnostic + 1,
                             diagnostic + 2, diagnostic + 3, CE_MODE_FLOAT))
            throw std::runtime_error("Warmup failed");
        double real_seconds = 0, io_seconds = 0;
        for (size_t row = 0; row < samples.size() / 256; ++row) {
            const int16_t *p = samples.data() + row * 256;
            auto start = std::chrono::steady_clock::now();
            const int rc = ce_core_run_real(p, p + 64, p + 128, p + 192, h, h + 64,
                                           diagnostic, diagnostic + 1, diagnostic + 2,
                                           diagnostic + 3, CE_MODE_FLOAT);
            real_seconds += std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
            if (rc) throw std::runtime_error("Floating reference failed");
            for (size_t k = 0; k < 64; ++k) {
                y1[k] = {p[k], p[64 + k]}; y2[k] = {p[128 + k], p[192 + k]};
            }
            uint32_t noise; int32_t snr, gate;
            start = std::chrono::steady_clock::now();
            const int rc_io = ce_core_run(y1, y2, hi, &noise, &snr, &gate, CE_MODE_FLOAT);
            io_seconds += std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
            if (rc_io) throw std::runtime_error("Int16 interface failed");
            int16_t io[128];
            for (size_t k = 0; k < 64; ++k) { io[k] = hi[k].i; io[k + 64] = hi[k].q; }
            write_values(real_output, h, 128); write_values(io_output, io, 128);
            write_values(diagnostics, diagnostic, 4);
        }
        std::cout << std::setprecision(17) << "{\"samples\":" << samples.size() / 256
                  << ",\"model_tag\":\"" << ce_core_tag() << "\",\"real_bytes\":" << ce_core_real_bytes()
                  << ",\"noise_mode\":" << ce_core_noise_mode()
                  << ",\"real_inference_seconds\":" << real_seconds
                  << ",\"int16_io_inference_seconds\":" << io_seconds << "}\n";
        return 0;
    } catch (const std::exception &e) { std::cerr << e.what() << '\n'; return 1; }
}
