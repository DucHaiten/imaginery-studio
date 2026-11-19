// Original Imaginery CPU implementation. No third-party source is embedded.
// The scalar per-pixel calculation matches temporal.py's NumPy reference.
// Threads own disjoint rows; each pixel visits taps in the same fixed order.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <exception>
#include <limits>
#include <stdexcept>
#include <thread>
#include <vector>

#if defined(_WIN32)
#define R2_EXPORT extern "C" __declspec(dllexport)
#else
#define R2_EXPORT extern "C" __attribute__((visibility("default")))
#endif

#ifndef IMAGINERY_R2_SOURCE_SHA256
#define IMAGINERY_R2_SOURCE_SHA256 "unrecorded"
#endif

R2_EXPORT int imaginery_r2_filter_abi() noexcept { return 1; }
R2_EXPORT const char *imaginery_r2_filter_source_sha256() noexcept {
    return IMAGINERY_R2_SOURCE_SHA256;
}

template <typename Function>
static void rows(int height, unsigned requested, Function function) {
    const unsigned count = std::max(1u, std::min(requested, static_cast<unsigned>(height)));
    if (count == 1) { function(0, height); return; }
    std::vector<std::thread> workers;
    workers.reserve(count - 1);
    try {
        for (unsigned index = 1; index < count; ++index) {
            const int begin = static_cast<int>((static_cast<std::int64_t>(height) * index) / count);
            const int end = static_cast<int>((static_cast<std::int64_t>(height) * (index + 1)) / count);
            workers.emplace_back([=, &function]() { function(begin, end); });
        }
        function(0, height / static_cast<int>(count));
    } catch (...) {
        for (auto &worker : workers) if (worker.joinable()) worker.join();
        throw;
    }
    for (auto &worker : workers) worker.join();
}

static float dot3(const float *a, const float *b) noexcept {
    return (a[0] * b[0] + a[1] * b[1]) + a[2] * b[2];
}

R2_EXPORT int imaginery_r2_atrous(
    int width, int height, int iterations, unsigned requested_threads,
    float normal_power, float luminance_sigma, float albedo_sigma, float depth_absolute,
    const float *input_rgba, const float *input_variance,
    const float *position, const float *normal, const float *albedo,
    const float *pixel_size, const std::int64_t *object_id, const std::int64_t *material_id,
    const std::uint8_t *valid, float *output_rgba, char *error, std::size_t error_capacity) noexcept {
    try {
        if (width < 1 || height < 1 || iterations < 0 || iterations > 4 || requested_threads < 1
            || requested_threads > 256 || !(normal_power > 0) || !(luminance_sigma > 0)
            || !(albedo_sigma > 0) || !(depth_absolute > 0)
            || !input_rgba || !input_variance || !position || !normal || !albedo
            || !pixel_size || !object_id || !material_id || !valid || !output_rgba)
            throw std::invalid_argument("Invalid R2 native arguments");
        const std::size_t pixels = static_cast<std::size_t>(width) * static_cast<std::size_t>(height);
        if (pixels > std::numeric_limits<std::size_t>::max() / (4 * sizeof(float)))
            throw std::length_error("R2 image allocation overflow");
        std::vector<float> first(input_rgba, input_rgba + pixels * 4), second(pixels * 4);
        std::vector<float> first_variance(input_variance, input_variance + pixels), second_variance(pixels);
        std::vector<float> luminance(pixels);
        float *current = first.data(), *next = second.data();
        float *variance = first_variance.data(), *next_variance = second_variance.data();
        constexpr int kernel[5] = {1, 4, 6, 4, 1};
        for (int iteration = 0; iteration < iterations; ++iteration) {
            const int stride = 1 << iteration;
            rows(height, requested_threads, [&](int begin, int end) {
                for (int y = begin; y < end; ++y)
                    for (int x = 0; x < width; ++x) {
                        const std::size_t p = static_cast<std::size_t>(y) * width + x;
                        const float *rgba = current + 4 * p;
                        luminance[p] = (rgba[0] * 0.2126f + rgba[1] * 0.7152f) + rgba[2] * 0.0722f;
                    }
            });
            rows(height, requested_threads, [&](int begin, int end) {
                for (int y = begin; y < end; ++y) {
                    for (int x = 0; x < width; ++x) {
                        const std::size_t p = static_cast<std::size_t>(y) * width + x;
                        const float *np = normal + 3 * p, *wp = position + 3 * p, *ap = albedo + 3 * p;
                        float total[4] = {0, 0, 0, 0};
                        float weight_sum = 0, variance_sum = 0;
                        const float plane_sigma = std::max((pixel_size[p] * stride) * 0.5f, depth_absolute);
                        for (int ky = 0; ky < 5; ++ky) {
                            const int ny = y + (ky - 2) * stride;
                            if (ny < 0 || ny >= height) continue;
                            for (int kx = 0; kx < 5; ++kx) {
                                const int nx = x + (kx - 2) * stride;
                                if (nx < 0 || nx >= width) continue;
                                const std::size_t q = static_cast<std::size_t>(ny) * width + nx;
                                float weight = static_cast<float>(kernel[ky] * kernel[kx]) / 256.f;
                                if (kx != 2 || ky != 2) {
                                    if (!valid[p] || !valid[q] || object_id[p] != object_id[q] || material_id[p] != material_id[q]) continue;
                                    const float normal_dot = std::max(dot3(np, normal + 3 * q), 0.f);
                                    if (normal_dot == 0.f) continue;
                                    const float difference[3] = {position[3*q] - wp[0], position[3*q+1] - wp[1], position[3*q+2] - wp[2]};
                                    const float plane = std::abs(dot3(difference, np));
                                    const float sigma = luminance_sigma * std::sqrt(std::max(variance[p] + variance[q], 0.f)) + 1e-4f;
                                    const float color_distance = std::abs(luminance[q] - luminance[p]) / sigma;
                                    const float albedo_difference[3] = {albedo[3*q] - ap[0], albedo[3*q+1] - ap[1], albedo[3*q+2] - ap[2]};
                                    const float albedo_distance = std::sqrt(dot3(albedo_difference, albedo_difference)) / albedo_sigma;
                                    const float exponent = (-plane / plane_sigma - color_distance) - albedo_distance;
                                    const float normal_weight = std::pow(normal_dot, normal_power);
                                    const float range_weight = std::exp(exponent);
                                    // NumPy's bool-times-kernel promotion uses a double
                                    // product here, then rounds the finished weight to float.
                                    weight = static_cast<float>((static_cast<double>(weight) * normal_weight) * range_weight);
                                }
                                const float *rgba = current + 4 * q;
                                for (int channel = 0; channel < 4; ++channel) total[channel] += rgba[channel] * weight;
                                weight_sum += weight;
                                variance_sum += (variance[q] * weight) * weight;
                            }
                        }
                        const float denominator = std::max(weight_sum, 1e-12f);
                        for (int channel = 0; channel < 4; ++channel) next[4*p + channel] = total[channel] / denominator;
                        next_variance[p] = variance_sum / std::max(weight_sum * weight_sum, 1e-12f);
                    }
                }
            });
            std::swap(current, next);
            std::swap(variance, next_variance);
        }
        std::memcpy(output_rgba, current, pixels * 4 * sizeof(float));
        return 0;
    } catch (const std::exception &failure) {
        if (error && error_capacity) std::snprintf(error, error_capacity, "%s", failure.what());
        return 1;
    } catch (...) {
        if (error && error_capacity) std::snprintf(error, error_capacity, "%s", "Unknown R2 native failure");
        return 2;
    }
}
