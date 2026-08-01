#pragma once

#include <cstdint>
#include <limits>
#include <stdexcept>

#if defined(_MSC_VER) && defined(_M_X64)
#include <intrin.h>
#elif !defined(__SIZEOF_INT128__)
#error "quant_core requires MSVC x64 intrinsics or compiler support for unsigned __int128"
#endif

namespace quant::core::wide {

struct DivisionResult {
    std::int64_t quotient{};
    std::uint64_t remainder{};
};

[[nodiscard]] inline std::uint64_t magnitude(std::int64_t value) noexcept {
    return value < 0
        ? static_cast<std::uint64_t>(-(value + 1)) + 1
        : static_cast<std::uint64_t>(value);
}

[[nodiscard]] inline std::int64_t signed_value(std::uint64_t value, bool negative) {
    constexpr auto negative_limit = std::uint64_t{1} << 63;
    if ((!negative && value > static_cast<std::uint64_t>(std::numeric_limits<std::int64_t>::max()))
        || (negative && value > negative_limit)) {
        throw std::overflow_error("signed 64-bit overflow");
    }
    if (negative && value == negative_limit) {
        return std::numeric_limits<std::int64_t>::min();
    }
    const auto converted = static_cast<std::int64_t>(value);
    return negative ? -converted : converted;
}

[[nodiscard]] inline DivisionResult multiply_divide(
    std::int64_t left, std::int64_t right, std::uint64_t denominator, bool half_up = false,
    bool ceil_positive = false
) {
    if (denominator == 0) {
        throw std::domain_error("division by zero");
    }
    const bool negative = (left < 0) != (right < 0);
    const auto left_magnitude = magnitude(left);
    const auto right_magnitude = magnitude(right);
    std::uint64_t quotient = 0;
    std::uint64_t remainder = 0;
#if defined(_MSC_VER) && defined(_M_X64)
    std::uint64_t high = 0;
    const auto low = _umul128(left_magnitude, right_magnitude, &high);
    if (high >= denominator) {
        throw std::overflow_error("128-bit quotient overflow");
    }
    quotient = _udiv128(high, low, denominator, &remainder);
#else
    using uint128 = unsigned __int128;
    const auto product = uint128{left_magnitude} * right_magnitude;
    quotient = static_cast<std::uint64_t>(product / denominator);
    remainder = static_cast<std::uint64_t>(product % denominator);
#endif
    const bool round_away = remainder != 0
        && ((half_up && remainder >= (denominator + 1) / 2)
            || (ceil_positive && !negative));
    if (round_away) {
        if (quotient == std::numeric_limits<std::uint64_t>::max()) {
            throw std::overflow_error("rounded quotient overflow");
        }
        ++quotient;
    }
    return {signed_value(quotient, negative), remainder};
}

[[nodiscard]] inline std::int64_t checked_add(std::int64_t left, std::int64_t right) {
    if ((right > 0 && left > std::numeric_limits<std::int64_t>::max() - right)
        || (right < 0 && left < std::numeric_limits<std::int64_t>::min() - right)) {
        throw std::overflow_error("signed addition overflow");
    }
    return left + right;
}

[[nodiscard]] inline std::int64_t checked_subtract(std::int64_t left, std::int64_t right) {
    if ((right < 0 && left > std::numeric_limits<std::int64_t>::max() + right)
        || (right > 0 && left < std::numeric_limits<std::int64_t>::min() + right)) {
        throw std::overflow_error("signed subtraction overflow");
    }
    return left - right;
}

[[nodiscard]] inline std::int64_t checked_multiply(std::int64_t left, std::int64_t right) {
    return multiply_divide(left, right, 1).quotient;
}

[[nodiscard]] inline int compare_nonnegative_products(
    std::int64_t left, std::uint64_t left_multiplier,
    std::int64_t right, std::uint64_t right_multiplier
) {
    if (left < 0 || right < 0) {
        throw std::domain_error("product comparison requires non-negative values");
    }
#if defined(_MSC_VER) && defined(_M_X64)
    std::uint64_t left_high = 0;
    std::uint64_t right_high = 0;
    const auto left_low = _umul128(
        static_cast<std::uint64_t>(left), left_multiplier, &left_high
    );
    const auto right_low = _umul128(
        static_cast<std::uint64_t>(right), right_multiplier, &right_high
    );
    if (left_high != right_high) {
        return left_high < right_high ? -1 : 1;
    }
    return left_low == right_low ? 0 : (left_low < right_low ? -1 : 1);
#else
    using uint128 = unsigned __int128;
    const auto left_product = uint128{static_cast<std::uint64_t>(left)} * left_multiplier;
    const auto right_product = uint128{static_cast<std::uint64_t>(right)} * right_multiplier;
    return left_product == right_product ? 0 : (left_product < right_product ? -1 : 1);
#endif
}

}  // namespace quant::core::wide
