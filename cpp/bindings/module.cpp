#include "quant/core/application.hpp"
#include "quant/core/engine.hpp"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include <pybind11/stl/filesystem.h>

#include <memory>

namespace py = pybind11;
using namespace quant::core;

namespace {

PyObject* quant_error_type = nullptr;

class PythonStrategy final : public IStrategy {
public:
    explicit PythonStrategy(py::object callback) : callback_(std::move(callback)) {}

    TargetPortfolio on_after_close(const StrategyContext& context) override {
        py::gil_scoped_acquire acquire;
        return callback_(context).cast<TargetPortfolio>();
    }

private:
    py::object callback_;
};

class PythonProgressObserver final : public IProgressObserver {
public:
    explicit PythonProgressObserver(py::object callback) : callback_(std::move(callback)) {}

    void on_progress(const BacktestProgress& progress) override {
        py::gil_scoped_acquire acquire;
        py::dict value;
        value["completed_days"] = progress.completed_days;
        value["total_days"] = progress.total_days;
        value["trading_date"] = progress.trading_date;
        value["phase"] = progress.phase;
        callback_(value);
    }

private:
    py::object callback_;
};

}  // namespace

PYBIND11_MODULE(_quant_core, module) {
    module.doc() = "Deterministic A-share daily backtest core";

    py::class_<TargetPosition>(module, "TargetPosition")
        .def(py::init<>())
        .def_readwrite("instrument_id", &TargetPosition::instrument_id)
        .def_property(
            "weight",
            [](const TargetPosition& value) { return value.weight.to_string(); },
            [](TargetPosition& value, const std::string& weight) { value.weight = Weight::parse(weight); }
        );
    py::class_<TargetPortfolio>(module, "TargetPortfolio")
        .def(py::init<>())
        .def_readwrite("positions", &TargetPortfolio::positions);
    py::class_<StrategyContext>(module, "StrategyContext")
        .def_property_readonly("current_date", [](const StrategyContext& value) {
            return value.current_date;
        })
        .def_property_readonly("total_equity", [](const StrategyContext& value) {
            return value.total_equity.to_string();
        })
        .def("history", [](const StrategyContext& value, const std::string& instrument) {
            py::list result;
            for (const auto price : value.history(instrument)) {
                result.append(price.to_string());
            }
            return result;
        });

    const auto quant_error = py::exception<DomainError>(module, "QuantCoreError");
    quant_error_type = quant_error.ptr();
    py::register_exception_translator([](std::exception_ptr pointer) {
        try {
            if (pointer) {
                std::rethrow_exception(pointer);
            }
        } catch (const DomainError& error) {
            auto error_class = py::reinterpret_borrow<py::object>(quant_error_type);
            py::object instance = error_class(error.what());
            instance.attr("code") = error.code();
            instance.attr("retryable") = error.retryable();
            instance.attr("details") = py::cast(error.details());
            PyErr_SetObject(quant_error_type, instance.ptr());
        }
    });

    module.def(
        "run_backtest_json",
        [](const std::string& request, const std::string& data_root,
           const std::string& artifact_root, py::object strategy, py::object progress) {
            std::unique_ptr<PythonStrategy> strategy_adapter;
            std::unique_ptr<PythonProgressObserver> progress_adapter;
            if (!strategy.is_none()) {
                strategy_adapter = std::make_unique<PythonStrategy>(std::move(strategy));
            }
            if (!progress.is_none()) {
                progress_adapter = std::make_unique<PythonProgressObserver>(std::move(progress));
            }
            py::gil_scoped_release release;
            return run_backtest_json(
                request, data_root, artifact_root, strategy_adapter.get(), progress_adapter.get()
            );
        },
        py::arg("request"), py::arg("data_root"), py::arg("artifact_root"),
        py::arg("strategy") = py::none(), py::arg("progress") = py::none()
    );
    module.def("verify_experiment_json", &verify_experiment_json);
}
