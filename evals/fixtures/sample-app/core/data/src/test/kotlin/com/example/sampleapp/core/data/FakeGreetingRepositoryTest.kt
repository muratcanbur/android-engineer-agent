package com.example.sampleapp.core.data

import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

class FakeGreetingRepositoryTest {
    @Test
    fun `initial greeting emits Android`() = runTest {
        val repo = FakeGreetingRepository()
        assertEquals("Android", repo.observeGreeting().first())
    }
}
