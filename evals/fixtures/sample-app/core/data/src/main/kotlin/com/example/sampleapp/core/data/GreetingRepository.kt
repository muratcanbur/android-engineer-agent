package com.example.sampleapp.core.data

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow

interface GreetingRepository {
    fun observeGreeting(): Flow<String>
    suspend fun updateName(name: String)
}

class FakeGreetingRepository(
    initialName: String = "Android",
) : GreetingRepository {
    private val nameFlow = MutableStateFlow(initialName)

    override fun observeGreeting(): Flow<String> = nameFlow

    override suspend fun updateName(name: String) {
        // Intentional bug for eval 01: forgets to trim whitespace
        nameFlow.value = name
    }
}
