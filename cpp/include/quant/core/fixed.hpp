#pragma once

#include "quant/core/wide_math.hpp"

#include <charconv>
#include <compare>
#include <cstdint>
#include <limits>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>

namespace quant::core {

class DomainError : public std::runtime_error {
public:
    DomainError(
        std::string code, std::string summary, bool retryable = false,
        std::map<std::string, std::string> details = {}
    ) : std::runtime_error(summary), code_(std::move(code)), retryable_(retryable),
        details_(std::move(details)) {}

    [[nodiscard]] const std::string& code() const noexcept { return code_; }
    [[nodiscard]] bool retryable() const noexcept { return retryable_; }
    [[nodiscard]] const std::map<std::string, std::string>& details() const noexcept {
        return details_;
    }

private:
    std::string code_;
    bool retryable_;
    std::map<std::string, std::string> details_;
};

template <std::int64_t Scale>
class Fixed final {
public:
    constexpr Fixed() = default;

    [[nodiscard]] static constexpr Fixed from_raw(std::int64_t value) noexcept {
        return Fixed(value);
    }

    [[nodiscard]] static Fixed parse(std::string_view text) {
        if (text.empty()) {
            throw DomainError("INVALID_DECIMAL", "Decimal value is empty.");
        }
        bool negative = false;
        if (text.front() == '-' || text.front() == '+') {
            negative = text.front() == '-';
            text.remove_prefix(1);
        }
        if (text.empty()) {
            throw DomainError("INVALID_DECIMAL", "Decimal value contains no digits.");
        }
        const auto point = text.find('.');
        const auto whole_text = text.substr(0, point);
        const auto fraction_text = point == std::string_view::npos
            ? std::string_view{}
            : text.substr(point + 1);
        if (whole_text.empty() || fraction_text.size() > decimal_places()) {
            throw DomainError("INVALID_DECIMAL_SCALE", "Decimal has an unsupported scale.");
        }
        std::int64_t whole = parse_digits(whole_text);
        std::int64_t fraction = fraction_text.empty() ? 0 : parse_digits(fraction_text);
        for (std::size_t index = fraction_text.size(); index < decimal_places(); ++index) {
            fraction = checked_multiply(fraction, 10);
        }
        const auto magnitude = checked_add(checked_multiply(whole, Scale), fraction);
        if (negative && magnitude == std::numeric_limits<std::int64_t>::min()) {
            throw DomainError("DECIMAL_OVERFLOW", "Decimal value overflowed.");
        }
        return from_raw(negative ? -magnitude : magnitude);
    }

    [[nodiscard]] std::int64_t raw() const noexcept { return value_; }

    [[nodiscard]] std::string to_string() const {
        const bool negative = value_ < 0;
        const auto magnitude = wide::magnitude(value_);
        const auto whole = magnitude / Scale;
        auto fraction = magnitude % Scale;
        std::string result = std::to_string(whole);
        result.push_back('.');
        std::string digits = std::to_string(fraction);
        result.append(decimal_places() - digits.size(), '0');
        result.append(digits);
        return negative ? "-" + result : result;
    }

    [[nodiscard]] Fixed operator+(Fixed other) const {
        return from_raw(checked_add(value_, other.value_));
    }
    [[nodiscard]] Fixed operator-(Fixed other) const {
        return from_raw(checked_subtract(value_, other.value_));
    }
    Fixed& operator+=(Fixed other) {
        value_ = checked_add(value_, other.value_);
        return *this;
    }
    Fixed& operator-=(Fixed other) {
        value_ = checked_subtract(value_, other.value_);
        return *this;
    }
    auto operator<=>(const Fixed&) const = default;

    template <std::int64_t OtherScale>
    [[nodiscard]] Fixed multiply(Fixed<OtherScale> other) const {
        try {
            return from_raw(
                wide::multiply_divide(value_, other.raw(), OtherScale, true).quotient
            );
        } catch (const std::overflow_error&) {
            throw DomainError("DECIMAL_OVERFLOW", "Fixed-point multiplication overflowed.");
        }
    }

    [[nodiscard]] Fixed multiply_integer(std::int64_t quantity) const {
        try {
            return from_raw(wide::checked_multiply(value_, quantity));
        } catch (const std::overflow_error&) {
            throw DomainError("DECIMAL_OVERFLOW", "Fixed-point integer multiplication overflowed.");
        }
    }

private:
    explicit constexpr Fixed(std::int64_t value) noexcept : value_(value) {}

    [[nodiscard]] static consteval std::size_t decimal_places() {
        std::int64_t value = Scale;
        std::size_t count = 0;
        while (value > 1) {
            if (value % 10 != 0) {
                throw "Fixed scale must be a power of ten";
            }
            value /= 10;
            ++count;
        }
        return count;
    }

    [[nodiscard]] static std::int64_t parse_digits(std::string_view text) {
        std::int64_t value = 0;
        const auto result = std::from_chars(text.data(), text.data() + text.size(), value);
        if (result.ec != std::errc{} || result.ptr != text.data() + text.size()) {
            throw DomainError("INVALID_DECIMAL", "Decimal contains invalid digits.");
        }
        return value;
    }

    [[nodiscard]] static std::int64_t checked_add(std::int64_t left, std::int64_t right) {
        try {
            return wide::checked_add(left, right);
        } catch (const std::overflow_error&) {
            throw DomainError("DECIMAL_OVERFLOW", "Fixed-point addition overflowed.");
        }
    }

    [[nodiscard]] static std::int64_t checked_subtract(std::int64_t left, std::int64_t right) {
        try {
            return wide::checked_subtract(left, right);
        } catch (const std::overflow_error&) {
            throw DomainError("DECIMAL_OVERFLOW", "Fixed-point subtraction overflowed.");
        }
    }

    [[nodiscard]] static std::int64_t checked_multiply(
        std::int64_t left, std::int64_t right
    ) {
        try {
            return wide::checked_multiply(left, right);
        } catch (const std::overflow_error&) {
            throw DomainError("DECIMAL_OVERFLOW", "Fixed-point parse overflowed.");
        }
    }

    std::int64_t value_{0};
};

using Price = Fixed<10'000>;
using Money = Fixed<10'000>;
using Rate = Fixed<10'000'000'000>;
using Weight = Fixed<10'000'000'000>;

[[nodiscard]] inline Money notional(Price price, std::int64_t quantity) {
    return Money::from_raw(price.multiply_integer(quantity).raw());
}

[[nodiscard]] inline Money apply_rate(Money value, Rate rate) {
    return value.multiply(rate);
}

[[nodiscard]] inline std::int64_t floor_quantity(Money value, Price price) {
    if (price.raw() <= 0 || value.raw() < 0) {
        throw DomainError("INVALID_DIVISION", "Quantity conversion requires positive price.");
    }
    return value.raw() / price.raw();
}

[[nodiscard]] inline std::int64_t floor_participation(std::int64_t quantity, Rate rate) {
    if (quantity < 0 || rate.raw() < 0 || rate.raw() > 10'000'000'000LL) {
        throw DomainError(
            "INVALID_PARTICIPATION",
            "Participation requires non-negative quantity and a rate in [0, 1]."
        );
    }
    try {
        return wide::multiply_divide(quantity, rate.raw(), 10'000'000'000LL).quotient;
    } catch (const std::overflow_error&) {
        throw DomainError("DECIMAL_OVERFLOW", "Participation quantity overflowed.");
    }
}

}  // namespace quant::core
