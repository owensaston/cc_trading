#include "quant/core/version.hpp"

#include "test_framework.hpp"

#include <string>

TEST_CASE("version is exposed") {
    REQUIRE(std::string{quant::core::version()} == "0.1.0");
}
