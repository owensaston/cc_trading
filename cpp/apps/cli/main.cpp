#include "quant/core/application.hpp"
#include "quant/core/fixed.hpp"
#include "quant/core/version.hpp"

#include <nlohmann/json.hpp>

#include <fstream>
#include <iostream>
#include <string>

namespace {

std::string read_file(const std::string& path) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) {
        throw quant::core::DomainError("REQUEST_FILE_MISSING", "Request file cannot be opened.");
    }
    return {std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>()};
}

std::string argument(int argc, char** argv, const std::string& name) {
    for (int index = 2; index + 1 < argc; ++index) {
        if (argv[index] == name) {
            return argv[index + 1];
        }
    }
    throw quant::core::DomainError("MISSING_ARGUMENT", "Required CLI argument is missing: " + name);
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 2 && std::string{argv[1]} == "version") {
            std::cout << "{\"version\":\"" << quant::core::version() << "\"}\n";
            return 0;
        }
        if (argc >= 2 && std::string{argv[1]} == "backtest") {
            std::cout << quant::core::run_backtest_json(
                read_file(argument(argc, argv, "--request")),
                argument(argc, argv, "--data-root"),
                argument(argc, argv, "--artifact-root")
            ) << '\n';
            return 0;
        }
        if (argc >= 2 && std::string{argv[1]} == "verify-experiment") {
            std::cout << quant::core::verify_experiment_json(
                argument(argc, argv, "--artifact-root"),
                argument(argc, argv, "--experiment-id")
            ) << '\n';
            return 0;
        }
        throw quant::core::DomainError("INVALID_COMMAND", "Unknown quant_core_cli command.");
    } catch (const quant::core::DomainError& error) {
        std::cerr << nlohmann::json({
            {"error", {
                {"code", error.code()},
                {"summary", error.what()},
                {"retryable", error.retryable()},
                {"details", error.details()},
            }},
        }).dump() << '\n';
        return 2;
    } catch (const std::exception& error) {
        std::cerr << nlohmann::json({
            {"error", {
                {"code", "INTERNAL_ERROR"},
                {"summary", error.what()},
                {"retryable", false},
                {"details", nlohmann::json::object()},
            }},
        }).dump() << '\n';
        return 3;
    }
}
