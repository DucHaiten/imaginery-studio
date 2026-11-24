// Based on Mitsuba 3.9.1 src/core/bitmap.cpp EXRThreadPool.
// See MITSUBA-LICENSE.txt. The task dispatch changes only the serial condition.
#include <IlmThreadPool.h>
#include <nanothread/nanothread.h>
#include <drjit-core/jit.h>
#include <algorithm>
#include <mutex>
#include <stdexcept>

namespace {
class ExactEXRThreadPool final : public IlmThread::ThreadPoolProvider {
public:
    int numThreads() const override {
        return std::max(1, static_cast<int>(pool_size()));
    }

    void setNumThreads(int) override {
        throw std::runtime_error("EXR thread count belongs to the native render pool");
    }

    void addTask(IlmThread::Task *task) override {
        Task *pending = drjit::do_async([task]() {
            task->execute();
            IlmThread::TaskGroup *group = task->group();
            delete task;
            group->finishOneTask();
        });
        // pool_size includes the caller. At 1 there are no worker threads;
        // the caller must execute the task before OpenEXR waits on its group.
        if (pool_size() <= 1)
            task_wait_and_release(pending);
        else
            task_release(pending);
    }

    void finish() override {}
};
std::once_flag installed;
}

#if defined(_WIN32)
#define IMAGINERY_EXPORT __declspec(dllexport)
#else
#define IMAGINERY_EXPORT __attribute__((visibility("default")))
#endif

extern "C" IMAGINERY_EXPORT int imaginery_install_exr_threadpool() noexcept {
    try {
        std::call_once(installed, []() {
            IlmThread::ThreadPool::globalThreadPool().setThreadProvider(new ExactEXRThreadPool());
        });
        return 1;
    } catch (...) {
        return 0;
    }
}

// A read-only query from the same verified core already used by Dr.Jit.
// Calling it does not install the EXR provider or change the native pool.
extern "C" IMAGINERY_EXPORT uint32_t imaginery_llvm_packet_width() noexcept {
    return jit_llvm_vector_width();
}
